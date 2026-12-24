"""Offline coverage checks using synthetic observations."""
from datetime import UTC
from decimal import Decimal, localcontext
import os
import subprocess
import sys
import unittest
from unittest.mock import patch
from uuid import UUID

from app.data import duplicates, revisions
from app.data.coverage import (
    ExpectedBar, evaluate_macro_coverage, evaluate_market_coverage, evaluate_news_coverage,
)
from app.schemas.quality import IssueCode, QualityPolicy, QualityStatus
from tests.test_data_contracts import BAR, END, LATER, MACRO, NEWS, SOURCE, START

WINDOW = dict(range_start=START, as_of=END, data_mode="SAMPLE")
OTHER = UUID(int=2)
SLOT = dict(instrument="ASSET_A", timeframe="1h", bar_open_at=START,
            bar_close_at=END, expected_available_at=END)


def market(rows, slots=None, **kwargs):
    return evaluate_market_coverage(rows, WINDOW, instruments=["ASSET_A"], timeframe="1h",
                                    expected_bars=slots, **kwargs)


def macro(rows, names=("SAMPLE_RATE",), **kwargs):
    return evaluate_macro_coverage(rows, WINDOW, indicators=names, **kwargs)


class MarketTests(unittest.TestCase):
    def test_imprecise_open_cannot_cover_slot(self):
        row = BAR | dict(bar_open_at="2025-03-01T09:00:00.0000001Z")
        result = market([row], [SLOT])
        self.assertEqual(result.report.counts.invalid, 1)
        self.assertEqual(result.diagnostics[0].covered, 0)
        self.assertEqual(result.resolution.records, ())
        self.assertIsNone(result.usable_records)
        codes = {issue.code for issue in result.report.issues}
        self.assertIn(IssueCode.INVALID_RECORD, codes)
        self.assertIn(IssueCode.MISSING_MARKET_BAR, codes)

    def test_imprecise_open_outside_window_keeps_exclusion(self):
        row = BAR | dict(bar_open_at="2025-03-01T09:00:00.0000001Z")
        result = market([BAR, row | dict(available_at=LATER),
                         row | dict(available_at="2025-03-01T08:59:59Z")], [SLOT])
        counts = result.report.counts
        self.assertEqual((counts.future_excluded, counts.before_window_excluded), (1, 1))
        self.assertEqual((counts.accepted, counts.invalid), (1, 0))
        self.assertEqual(result.report.status, QualityStatus.PASS)
        self.assertEqual(result.usable_records, market([BAR], [SLOT]).usable_records)

    def test_microsecond_open_matches_exact_utc_slot(self):
        row = BAR | dict(bar_open_at="2025-03-01T14:30:00.123456+05:30")
        slot = SLOT | dict(bar_open_at="2025-03-01T09:00:00.123456Z")
        result = market([row], [slot])
        self.assertEqual(result.diagnostics[0].covered, 1)
        self.assertEqual(result.usable_records[0].bar_open_at.microsecond, 123456)

    def test_presence_only(self):
        result = market([BAR])
        self.assertIsNone(result.diagnostics[0].ratio)
        self.assertIsNone(result.diagnostics[0].expected)
        self.assertEqual(result.usable_records[0].close_price, Decimal(BAR["close_price"]))
        missing = market([])
        self.assertIsNone(missing.usable_records)
        self.assertEqual(missing.report.issues[0].code, IssueCode.MISSING_INSTRUMENT)

    def test_resolve_once_preserve_identity_and_warning(self):
        batch = duplicates.resolve_market_bars([BAR, BAR], WINDOW)
        with patch.object(duplicates, "resolve_market_bars", return_value=batch) as resolve:
            result = market(iter([BAR, BAR]), [ExpectedBar(**SLOT)])
        resolve.assert_called_once()
        self.assertIs(result.resolution, batch)
        self.assertEqual(result.report, batch.report)
        self.assertEqual(result.report.status, QualityStatus.WARNING)
        self.assertEqual(len(result.usable_records), 1)

    def test_exact_utc_boundaries(self):
        slot = SLOT | dict(bar_close_at="2025-03-01T15:30:00+05:30")
        result = market([BAR], [slot])
        self.assertEqual(str(result.diagnostics[0].ratio), "1.000000")
        self.assertIs(result.usable_records[0].bar_close_at.tzinfo, UTC)
        earlier = BAR | dict(bar_open_at="2025-03-01T08:00:00Z", bar_close_at=START,
                             available_at=START)
        self.assertEqual(market([earlier], [SLOT | dict(bar_open_at=earlier["bar_open_at"],
                         bar_close_at=START, expected_available_at=START)]).diagnostics[0].covered, 1)

    def test_strict_interval(self):
        for change in [dict(bar_open_at="2025-03-01T09:01:00Z"),
                       dict(bar_close_at="2025-03-01T09:59:00Z")]:
            result = market([BAR | change], [SLOT])
            self.assertEqual(result.report.issues[0].code, IssueCode.MISSING_MARKET_BAR)
            self.assertEqual(len(result.diagnostics[0].unexpected), 1)
            self.assertEqual(result.report.counts.accepted, 1)
            self.assertIsNone(result.usable_records)

    def test_scope_exclusions(self):
        for change in [dict(instrument="B"), dict(source_id=OTHER), dict(timeframe="1d"),
                       dict(adjustment_type="SPLIT")]:
            result = market([BAR | change], [SLOT], source_id=SOURCE)
            self.assertEqual(result.report.counts.other_policy_exclusions, 1)
            self.assertEqual(result.diagnostics[0].covered, 0)
            self.assertIsNone(result.usable_records)

    def test_no_cross_source_inference(self):
        with self.assertRaises(ValueError):
            market([BAR, BAR | dict(source_id=OTHER)])
        self.assertEqual(market([BAR, BAR | dict(source_id=OTHER, available_at=LATER)],
                                [SLOT]).report.status, QualityStatus.PASS)

    def test_no_due_slots(self):
        slot = SLOT | dict(expected_available_at=LATER)
        self.assertIsNone(market([BAR], [slot]).diagnostics[0].ratio)
        result = market([], [slot])
        self.assertEqual(result.report.issues, ())
        self.assertEqual(result.report.status, QualityStatus.FAIL)

    def test_invalid_schedule(self):
        for slots in [[SLOT, SLOT], [SLOT | dict(instrument="B")], [SLOT | dict(timeframe="1d")],
                      [SLOT | dict(bar_close_at=START)], [SLOT | dict(expected_available_at=START)],
                      [SLOT | dict(bar_open_at=START[:-1])],
                      [SLOT | dict(bar_open_at=START[:-1] + ".0000001Z")]]:
            with self.assertRaises(ValueError):
                market([], slots)

    def test_grouped_gaps_deterministic_ratio_and_revision_slots(self):
        def hour(h):
            return f"2025-03-01T{h:02}:00:00Z"

        slots = [SLOT | dict(bar_open_at=hour(h), bar_close_at=hour(h+1)) for h in range(4, 10)]
        rows = [BAR | dict(bar_open_at=hour(h), bar_close_at=hour(h+1), source_reference=str(h))
                for h in (5, 8)]
        rows.append(rows[0] | dict(revision_number=2))
        with localcontext() as ctx:
            ctx.prec = 2
            result = market(rows, slots)
            data = result.diagnostics[0]
            self.assertEqual(data.ratio, Decimal("0.333333"))
        self.assertEqual(result, market(reversed(rows), reversed(slots)))
        self.assertEqual([len(g) for g in data.gaps], [1, 2, 1])
        self.assertEqual((data.expected, data.covered), (6, 2))
        self.assertEqual(result.report.counts.accepted, 3)
        self.assertEqual(len(result.report.issues), 3)
        self.assertIsNone(result.usable_records)

    def test_missing_expectations_never_add_rows(self):
        rows = [BAR | dict(available_at=LATER), dict(available_at="2024-01-01T00:00:00Z"),
                BAR | dict(volume="-1")]
        result = market(rows, [SLOT])
        counts = result.report.counts
        self.assertEqual((counts.received, counts.future_excluded, counts.before_window_excluded,
                          counts.invalid, counts.accepted), (3, 1, 1, 1, 0))
        self.assertEqual(result.resolution.report.counts, counts)
        self.assertTrue(set(result.resolution.report.issues) <= set(result.report.issues))


class NewsTests(unittest.TestCase):
    def test_unordered_instruments_block_batch_once(self):
        for collection in (set, frozenset):
            with self.subTest(collection=collection):
                bad = NEWS | dict(instruments=collection(["B", "A"]))
                result = evaluate_news_coverage([bad, NEWS], WINDOW)
                counts = result.report.counts
                self.assertEqual((counts.received, counts.accepted, counts.invalid), (2, 1, 1))
                self.assertEqual(result.report.issues[0].code, IssueCode.INVALID_RECORD)
                self.assertEqual(result.resolution.records[0].instruments, ("ASSET_A",))
                self.assertIsNone(result.usable_records)

    def test_complete_news_result_stable_across_hash_seeds(self):
        script = """
from tests.test_coverage import NEWS, WINDOW, evaluate_news_coverage
for instruments in (['D', 'C', 'A', 'B'], ('D', 'C', 'A', 'B'), {'A', 'B', 'C', 'D'}):
    print(repr(evaluate_news_coverage([NEWS | dict(instruments=instruments)], WINDOW)))
"""
        outputs = [subprocess.check_output(
            [sys.executable, "-B", "-c", script], env=dict(os.environ, PYTHONHASHSEED=seed),
            text=True, timeout=30,
        ) for seed in ("1", "2")]
        self.assertEqual(outputs[0], outputs[1])
        ordered = NEWS | dict(instruments=["D", "C", "A", "B"])
        self.assertEqual(evaluate_news_coverage([ordered], WINDOW),
                         evaluate_news_coverage([ordered], WINDOW))

    def test_empty_and_future_only(self):
        for rows in [[], [NEWS | dict(available_at=LATER)]]:
            result = evaluate_news_coverage(rows, WINDOW, instruments=["B"])
            self.assertEqual(result.usable_records, ())
            self.assertEqual(result.report.status, QualityStatus.PASS)
            self.assertEqual(result.diagnostics.without_news, ("B",))
            self.assertIsNone(result.diagnostics.latest_available_at)

    def test_general_and_multi_instrument_events(self):
        rows = [NEWS | dict(instruments=[], available_at=START, source_reference="general"),
                NEWS | dict(instruments=["A", "B", "C"])]
        with patch.object(duplicates, "resolve_news_events", wraps=duplicates.resolve_news_events) as fn:
            result = evaluate_news_coverage(rows, WINDOW, instruments=["A", "B", "D"])
        fn.assert_called_once()
        data = result.diagnostics
        self.assertEqual((data.events, data.unscoped), (2, 1))
        self.assertEqual(data.with_news, ("A", "B"))
        self.assertEqual(data.without_news, ("D",))
        self.assertLess(data.earliest_available_at, data.latest_available_at)

    def test_malformed_or_unrelated_is_not_valid_empty(self):
        for row in [{}, NEWS]:
            result = evaluate_news_coverage([row], WINDOW, instruments=["B"])
            self.assertIsNone(result.usable_records)
            self.assertEqual(result.report.counts.received, 1)


class MacroTests(unittest.TestCase):
    def test_selection_once_no_future_substitution(self):
        rows = [MACRO, MACRO | dict(revision_number=1), MACRO | dict(revision_number=3,
                available_at=LATER, unit="future")]
        with patch.object(revisions, "select_macro_revisions", wraps=revisions.select_macro_revisions) as fn:
            result = macro(rows)
        fn.assert_called_once()
        self.assertEqual(result.usable_records[0].revision_number, 2)
        self.assertEqual(result.report.counts.superseded_revisions, 1)
        self.assertEqual(result.report.counts.future_excluded, 1)
        self.assertEqual(result.report, result.resolution.report)

    def test_missing_required_and_optional(self):
        policy = QualityPolicy(optional_indicators=["OPT"])
        result = macro([MACRO], ["SAMPLE_RATE", "OPT"], policy=policy)
        self.assertEqual(result.report.status, QualityStatus.WARNING)
        self.assertEqual(result.report.issues[0].subject, "OPT")
        self.assertEqual(result.diagnostics.missing_optional, ("OPT",))
        result = macro([MACRO], ["SAMPLE_RATE", "NEED", "OPT"], policy=policy)
        self.assertEqual(result.diagnostics.missing_required, ("NEED",))
        self.assertEqual(result.report.counts.received, 1)
        self.assertIsNone(result.usable_records)
        self.assertIsNone(macro([], ["OPT"], policy=policy).usable_records)

    def test_blocked_family_not_present(self):
        result = macro([MACRO, MACRO | dict(revision_number=1, unit="other")])
        self.assertEqual(result.report.counts.conflicts, 2)
        self.assertEqual(result.diagnostics.missing_required, ("SAMPLE_RATE",))
        self.assertIsNone(result.usable_records)

    def test_region_scope(self):
        rows = [MACRO, MACRO | dict(region="OTHER", source_reference="new")]
        with self.assertRaises(ValueError):
            macro(rows)
        result = macro(rows, region="OTHER")
        self.assertEqual(result.report.counts.other_policy_exclusions, 1)
        self.assertIsNone(result.usable_records)
