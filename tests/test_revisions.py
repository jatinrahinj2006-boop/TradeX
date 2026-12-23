"""Offline point-in-time selection and exact accounting of historical releases."""
from collections import Counter
from decimal import Decimal
from itertools import permutations
import unittest
from unittest.mock import patch
from uuid import UUID

from app.data import availability
from app.data.providers.sample import build_sample_registry
from app.data.revisions import select_macro_revisions
from app.schemas.quality import IssueCode, QualityStatus
from tests.test_availability import AFTER, BEFORE, WINDOW
from tests.test_data_contracts import END, MACRO, START
from tests.test_sample_providers import records, window

R1 = MACRO | dict(revision_number=1, source_reference="release:1", released_at=START,
                  available_at=START, value="1.000")
R2 = MACRO | dict(source_reference="release:2", released_at=END, value="2.0000000000000000000001")
R3 = R2 | dict(revision_number=3, source_reference="release:3", value="3.00")


class RevisionTests(unittest.TestCase):
    def test_fixture_historical_cutoffs(self):
        rows = records(build_sample_registry())[2]
        inflation = [r for r in rows if r.indicator_code == "SAMPLE_INFLATION"]
        for cutoff, revision in [
            ("2025-01-10T08:30:59.999999Z", 0), ("2025-01-10T08:31:00Z", 1),
            ("2025-02-10T08:30:59.999999Z", 1), ("2025-02-10T14:01:00+05:30", 2),
            ("2025-03-10T08:31:00Z", 3),
        ]:
            with self.subTest(cutoff=cutoff):
                result = select_macro_revisions(reversed(inflation), window(cutoff))
                self.assertEqual(result.records, tuple(inflation[max(0, revision-1):revision]))
                self.assertEqual(result.report.counts.future_excluded, 3 - revision)
                self.assertEqual(result.report.counts.superseded_revisions, max(0, revision-1))

    def test_full_fixture_accounting(self):
        rows = records(build_sample_registry())[2]
        result = select_macro_revisions(rows, window())
        self.assertEqual(result.records, (rows[0], rows[-1]))
        self.assertEqual(result.report.status, QualityStatus.PASS)
        c = result.report.counts
        self.assertEqual((c.received, c.accepted, c.superseded_revisions), (4, 2, 2))
        self.assertEqual([e.record for e in result.exclusions], list(rows[1:3]))
        self.assertTrue(all(e.code == IssueCode.SUPERSEDED_REVISION for e in result.exclusions))

    def test_gaps_ties_and_single_late_release(self):
        for rows in ([R3], [R3, R1], [R3, R2], [R2, R1, R3]):
            result = select_macro_revisions(rows, WINDOW)
            self.assertEqual([r.revision_number for r in result.records], [3])
            self.assertEqual(result.report.status, QualityStatus.PASS)

    def test_no_pre_window_carry_forward(self):
        late = WINDOW.model_dump() | {"range_start": END}
        result = select_macro_revisions([R1], late)
        self.assertEqual(result.records, ())
        self.assertEqual(result.report.counts.before_window_excluded, 1)
        self.assertEqual(select_macro_revisions([R1, R3], late).records[0].revision_number, 3)

    def test_source_indicator_region_and_period_isolation(self):
        for change in ({"region": "B"}, {"indicator_code": "OTHER"},
                       {"source_id": UUID("22222222-2222-4222-8222-222222222222")},
                       {"reference_period_end": "2025-01-30"},
                       {"reference_period_start": "2025-01-02"}):
            with self.subTest(change=change):
                result = select_macro_revisions([R1, R2 | change], WINDOW)
                self.assertEqual(len(result.records), 2)
                self.assertFalse(result.exclusions)

    def test_invalid_release_or_availability_order_blocks_entire_family(self):
        middle = "2025-03-01T09:30:00Z"
        for low, high in (
            (R1 | dict(released_at=middle, available_at=middle), R2 | dict(released_at=START)),
            (R1 | dict(available_at=END), R2 | dict(released_at=middle, available_at=middle)),
        ):
            result = select_macro_revisions([high, R3, low], WINDOW)
            self.assertFalse(result.records)
            self.assertEqual(result.report.counts.invalid, 3)
            self.assertEqual(result.report.status, QualityStatus.FAIL)
            self.assertEqual({i.code for i in result.report.issues}, {IssueCode.INVALID_REVISION_ORDER})

    def test_unit_change_blocks_one_family_without_conversion(self):
        independent = R1 | dict(indicator_code="OTHER", source_reference="other")
        result = select_macro_revisions([R1, R2 | {"unit": "ratio"}, R3, independent], WINDOW)
        self.assertEqual([r.indicator_code for r in result.records], ["OTHER"])
        self.assertEqual(result.report.counts.conflicts, 3)
        self.assertEqual(result.report.counts.superseded_revisions, 0)
        self.assertEqual(result.report.status, QualityStatus.FAIL)

    def test_conflict_in_any_revision_blocks_older_and_newer(self):
        for rows in ([R1, R2, R2 | {"value": "5"}], [R1, R1 | {"value": "5"}, R2]):
            result = select_macro_revisions(rows, WINDOW)
            self.assertFalse(result.records)
            c = result.report.counts
            self.assertEqual((c.conflicts, c.other_policy_exclusions, c.superseded_revisions), (2, 1, 0))
            self.assertEqual(result.report.status, QualityStatus.FAIL)

    def test_unavailable_records_cannot_affect_selection(self):
        baseline = select_macro_revisions([R1, R2], WINDOW)
        extras = [
            R1 | {"available_at": BEFORE, "value": "100"},
            R2 | {"available_at": AFTER, "value": "999"},
            R3 | {"available_at": AFTER, "unit": "ratio"},
            R3 | {"available_at": AFTER, "value": "malformed"},
        ]
        result = select_macro_revisions([*extras, R2, R1], WINDOW)
        self.assertEqual(result.records, baseline.records)
        self.assertEqual(result.exclusions, baseline.exclusions)
        self.assertEqual(result.report.status, baseline.report.status)
        c = result.report.counts
        self.assertEqual((c.conflicts, c.invalid, c.before_window_excluded, c.future_excluded), (0, 0, 1, 3))

    def test_once_only_gate_and_exact_classification(self):
        other = R1 | dict(indicator_code="OTHER", source_reference="other")
        bad = other | dict(value="999")
        rows = [R1, R1, R2, R2, other, bad, {}, {}, {"available_at": AFTER}, {"available_at": BEFORE}]
        gate = availability.filter_macro_observations
        original = gate(rows, WINDOW)
        with patch.object(availability, "filter_macro_observations", wraps=gate) as called:
            result = select_macro_revisions(iter(rows), WINDOW)
            called.assert_called_once()
        self.assertEqual(result.availability_report, original.report)
        self.assertFalse(Counter(original.report.issues) - Counter(result.report.issues))
        self.assertEqual(Counter(original.records),
                         Counter(result.records) + Counter(e.record for e in result.exclusions))
        c = result.report.counts
        self.assertEqual((c.received, c.accepted, c.invalid, c.duplicates, c.conflicts,
                          c.superseded_revisions, c.future_excluded, c.before_window_excluded),
                         (10, 1, 2, 2, 2, 1, 1, 1))
        self.assertEqual(result.report.status, QualityStatus.FAIL)

    def test_inherited_error_cannot_be_downgraded(self):
        result = select_macro_revisions([R1, R2, R3 | {"value": "bad"}], WINDOW)
        self.assertEqual(result.report.status, QualityStatus.FAIL)
        self.assertEqual(result.report.counts.invalid, 1)
        self.assertEqual(result.report.counts.superseded_revisions, 1)

    def test_permutations_and_precision(self):
        rows = [R1, R1, R2, R2 | {"ingested_at": END}]
        baseline = select_macro_revisions(rows, WINDOW)
        self.assertEqual(baseline.report.status, QualityStatus.WARNING)
        self.assertEqual(baseline.records[0].value.as_tuple(), Decimal(R2["value"]).as_tuple())
        self.assertEqual(baseline.records[0].source_reference, R2["source_reference"])
        self.assertEqual(baseline.records[0].ingested_at, WINDOW.as_of)
        for order in permutations(rows):
            self.assertEqual(select_macro_revisions(order, WINDOW), baseline)
