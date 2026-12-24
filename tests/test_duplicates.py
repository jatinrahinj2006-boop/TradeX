"""Offline identity, conflict and provenance checks across the four categories."""
from copy import deepcopy
from itertools import permutations
import unittest
from unittest.mock import patch
from uuid import UUID

from app.data import availability, duplicates as dup
from app.schemas.quality import IssueCode, QualityStatus
from tests.test_availability import AFTER, BEFORE, WINDOW
from tests.test_data_contracts import BAR, END, MACRO, NEWS, PORTFOLIO, POSITION, START

OTHER = UUID("22222222-2222-4222-8222-222222222222")
CASES = (
    (dup.resolve_market_bars, "filter_market_bars", BAR, {"volume": "4"}),
    (dup.resolve_news_events, "filter_news_events", NEWS, {"headline": "Correction"}),
    (dup.resolve_macro_duplicates, "filter_macro_observations", MACRO, {"value": "4"}),
    (dup.resolve_portfolio_snapshots, "filter_portfolio_snapshots", PORTFOLIO, {"cash_balance": "4"}),
)


class DuplicateTests(unittest.TestCase):
    def test_submicrosecond_open_does_not_collapse_into_duplicate(self):
        imprecise = BAR | dict(bar_open_at="2025-03-01T09:00:00.0000001Z")
        result = dup.resolve_market_bars([imprecise, BAR], WINDOW)
        counts = result.report.counts
        self.assertEqual((counts.accepted, counts.invalid, counts.duplicates), (1, 1, 0))
        self.assertEqual(result.exclusions, ())
        self.assertEqual(result.records, dup.resolve_market_bars([BAR], WINDOW).records)

    def test_equivalent_copies_and_earliest_ingestion(self):
        for resolve, _, row, _ in CASES:
            with self.subTest(resolve=resolve):
                early = row | {"ingested_at": END}
                result = resolve([row, early, row], WINDOW)
                self.assertEqual(result.report.counts.duplicates, 2)
                self.assertEqual(result.report.status, QualityStatus.WARNING)
                self.assertEqual(result.records[0].ingested_at, WINDOW.as_of)
                self.assertEqual(result.records[0].source_reference, row["source_reference"])
                self.assertEqual(len(result.exclusions), 2)
                self.assertTrue(all(x.code == IssueCode.DUPLICATE_RECORD for x in result.exclusions))

    def test_decimal_scale_and_offset_equivalence(self):
        early = BAR | dict(volume="3.25000", ingested_at=END, available_at="2025-03-01T15:30:00+05:30")
        result = dup.resolve_market_bars([BAR, early], WINDOW)
        self.assertEqual(str(result.records[0].volume), "3.25000")
        self.assertEqual(result.report.counts.duplicates, 1)
        tiny_change = BAR | {"close_price": BAR["close_price"] + "0000000000001"}
        self.assertEqual(dup.resolve_market_bars([BAR, tiny_change], WINDOW).report.counts.conflicts, 2)

    def test_mixed_conflict_overrides_majority(self):
        for resolve, _, row, changes in CASES:
            with self.subTest(resolve=resolve):
                result = resolve([row, row, row | changes, row], WINDOW)
                self.assertEqual(result.records, ())
                self.assertEqual(result.report.counts.conflicts, 4)
                self.assertEqual(result.report.counts.duplicates, 0)
                self.assertEqual(result.report.status, QualityStatus.FAIL)

    def test_provider_and_revision_isolation(self):
        for resolve, _, row, changes in CASES:
            with self.subTest(resolve=resolve):
                items = [row, row | changes | {"source_id": OTHER}, row | {"revision_number": 3}]
                result = resolve(items, WINDOW)
                self.assertEqual(result.report.counts.accepted, 3)
                self.assertFalse(result.exclusions)

    def test_distinct_natural_identities(self):
        for resolve, row, changes in (
            (dup.resolve_market_bars, BAR, [{"instrument": "B"}, {"timeframe": "60m"},
                                          {"adjustment_type": "ADJUSTED"}, {"bar_open_at": BEFORE}]),
            (dup.resolve_macro_duplicates, MACRO, [{"region": "B"}, {"indicator_code": "OTHER"},
                                                   {"reference_period_start": "2024-12-01"}]),
            (dup.resolve_portfolio_snapshots, PORTFOLIO, [{"portfolio_reference": "B"}, {"as_of": END}]),
            (dup.resolve_news_events, NEWS, [{}]),
        ):
            for change in changes:
                other = row | change | {"source_reference": "distinct"}
                self.assertEqual(len(resolve([row, other], WINDOW).records), 2)

    def test_reference_collision_blocks_all_affected_identities(self):
        items = [BAR, BAR | {"instrument": "B"}, BAR | {"source_reference": "changed"},
                 BAR | {"instrument": "C", "source_reference": "independent"}]
        result = dup.resolve_market_bars(items, WINDOW)
        self.assertEqual([r.instrument for r in result.records], ["C"])
        self.assertEqual(result.report.counts.conflicts, 3)
        self.assertEqual(result.report.status, QualityStatus.FAIL)

    def test_incompatible_reference_same_natural_identity(self):
        for resolve, _, row, _ in CASES:
            if row is not NEWS:
                result = resolve([row, row | {"source_reference": "new"}], WINDOW)
                self.assertEqual(result.report.counts.conflicts, 2)

    def test_payload_metadata_conflicts(self):
        for resolve, row, changes in (
            (dup.resolve_market_bars, BAR, [{"currency": "EUR"}, {"close_price": "10.00"}]),
            (dup.resolve_news_events, NEWS, [{"summary": "New"}, {"published_at": END},
                                             {"available_at": START}]),
            (dup.resolve_macro_duplicates, MACRO, [{"unit": "ratio"}, {"released_at": END}]),
            (dup.resolve_portfolio_snapshots, PORTFOLIO, [{"net_asset_value": "55"},
                                                         {"positions": [POSITION | {"quantity": "1"}]}]),
        ):
            for change in changes:
                with self.subTest(change=change):
                    self.assertEqual(resolve([row, row | change], WINDOW).report.counts.conflicts, 2)

    def test_collection_order_ignored_but_multiplicity_preserved(self):
        for resolve, row, key, first, second in (
            (dup.resolve_news_events, NEWS, "instruments", "A", "B"),
            (dup.resolve_portfolio_snapshots, PORTFOLIO, "positions", POSITION,
             POSITION | {"instrument": "B"}),
        ):
            original = row | {key: [first, second]}
            switched = row | {key: [second, first]}
            repeated = row | {key: [first, first, second]}
            self.assertEqual(resolve([original, switched], WINDOW).report.counts.duplicates, 1)
            self.assertEqual(resolve([original, repeated], WINDOW).report.counts.conflicts, 2)

    def test_permutations_preserve_exact_representative_and_input(self):
        rows = [BAR, BAR | {"volume": "3.250"}, BAR | {"source_id": OTHER}]
        before = deepcopy(rows)
        expected = dup.resolve_market_bars(rows, WINDOW)
        for order in permutations(rows):
            result = dup.resolve_market_bars(iter(order), WINDOW)
            self.assertEqual(result, expected)
            self.assertEqual([r.model_dump_json() for r in result.records],
                             [r.model_dump_json() for r in expected.records])
        self.assertEqual(rows, before)

    def test_once_only_gate_and_inherited_quality(self):
        for resolve, name, row, changes in CASES:
            batch = [row, row, row | changes | {"available_at": AFTER},
                     row | changes | {"available_at": BEFORE}, {}]
            gate = getattr(availability, name)
            original = gate(batch, WINDOW).report
            with patch.object(availability, name, wraps=gate) as wrapped:
                result = resolve(iter(batch), WINDOW)
                wrapped.assert_called_once()
            self.assertEqual(result.availability_report, original)
            self.assertTrue(all(issue in result.report.issues for issue in original.issues))
            c = result.report.counts
            self.assertEqual((c.received, c.accepted, c.duplicates, c.invalid, c.conflicts,
                              c.future_excluded, c.before_window_excluded), (5, 1, 1, 1, 0, 1, 1))
            self.assertEqual(result.report.status, QualityStatus.FAIL)
            self.assertEqual(len(result.exclusions), 1)

    def test_empty_categories_keep_existing_status(self):
        for resolve, _, row, _ in CASES:
            expected = QualityStatus.PASS if row is NEWS else QualityStatus.FAIL
            self.assertEqual(resolve([], WINDOW).report.status, expected)
