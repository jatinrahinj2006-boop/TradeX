"""Offline policy and report contract checks for Phase 3C.1."""
from datetime import UTC, datetime
from decimal import Decimal
import unittest

from pydantic import ValidationError

from app.data.registry import Category
from app.schemas.ingestion import DataWindow
from app.schemas.quality import (
    CategoryQualityReport, DataQualityReport, IssueCode, IssueSeverity,
    QualityCounts, QualityIssue, QualityPolicy, QualityStatus,
)

WINDOW = DataWindow(range_start="2025-01-01T00:00:00Z",
                    as_of="2025-01-10T15:30:00+05:30", data_mode="SAMPLE")


def report(category=Category.MARKET, *, issues=(), **counts):
    return CategoryQualityReport(
        category=category, issues=issues,
        counts=QualityCounts(**(counts or {"received": 1, "accepted": 1})),
    )


def aggregate(*overrides, policy=QualityPolicy()):
    by_category = {item.category: item for item in overrides}
    return DataQualityReport(window=WINDOW, policy=policy, categories=tuple(
        by_category.get(category, report(category)) for category in Category
    ))


class QualitySchemaTests(unittest.TestCase):
    def test_policy_exact_precision_and_canonical_labels(self):
        self.assertEqual(QualityPolicy().portfolio_tolerance, Decimal("0.01"))
        amount = "0.00000000000000000000000000001"
        policy = QualityPolicy(portfolio_tolerance=amount, optional_indicators=[" B ", "A", "A"])
        self.assertEqual(policy.portfolio_tolerance, Decimal(amount))
        self.assertEqual(policy.optional_indicators, ("A", "B"))
        for bad in ("-1", "NaN", "Infinity", True, 0.1):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                QualityPolicy(portfolio_tolerance=bad)

    def test_window_uses_phase_3a_contract(self):
        self.assertEqual(aggregate().window.as_of, datetime(2025, 1, 10, 10, tzinfo=UTC))
        for changes in ({"data_mode": "REAL"}, {"as_of": "2025-01-10T10:00:00"},
                        {"as_of": "2024-12-31T23:59:59Z"}):
            with self.assertRaises(ValidationError):
                DataQualityReport(window=WINDOW.model_dump() | changes,
                                  categories=aggregate().categories)

    def test_counts_are_strict_and_reconcile(self):
        for bad in (-1, True, "1", 1.0):
            with self.assertRaises(ValidationError):
                QualityCounts(received=bad, accepted=bad)
        for received in (1, 3):
            with self.assertRaises(ValidationError):
                QualityCounts(received=received, accepted=1, duplicates=1)

    def test_all_categories_required_exactly_once(self):
        items = aggregate().categories
        for invalid in (items[:-1], items + items[:1], items[:-1] + items[:1]):
            with self.assertRaises(ValidationError):
                DataQualityReport(window=WINDOW, categories=invalid)

    def test_empty_news_distinct_from_provider_failure(self):
        empty = report(Category.NEWS, received=0, accepted=0)
        self.assertEqual(aggregate(empty).status, QualityStatus.PASS)
        issue = QualityIssue(code=IssueCode.PROVIDER_FAILURE, message="Provider unavailable")
        failed = report(Category.NEWS, issues=(issue,), received=0, accepted=0)
        self.assertFalse(aggregate(failed).research_ready)
        for category in (Category.MARKET, Category.MACRO, Category.PORTFOLIO):
            self.assertFalse(aggregate(report(category, received=0, accepted=0)).research_ready)

    def test_exclusions_and_superseded_revisions_are_informational(self):
        issues = tuple(QualityIssue(code=code, message="Excluded") for code in (
            IssueCode.OUTSIDE_WINDOW, IssueCode.FUTURE_OBSERVATION, IssueCode.SUPERSEDED_REVISION
        ))
        self.assertTrue(all(issue.severity == IssueSeverity.INFO for issue in issues))
        result = aggregate(report(Category.MACRO, issues=issues, received=5, accepted=1,
                                  superseded_revisions=2, future_excluded=1, before_window_excluded=1))
        self.assertEqual(result.status, QualityStatus.PASS)
        self.assertEqual(result.totals.received, 8)
        self.assertEqual(result.totals.accepted, 4)
        self.assertEqual(result.totals.superseded_revisions, 2)

    def test_warnings_do_not_mask_failures(self):
        warning = report(received=2, accepted=1, duplicates=1)
        self.assertEqual(aggregate(warning).status, QualityStatus.WARNING)
        self.assertTrue(aggregate(warning).research_ready)
        for field in ("invalid", "conflicts", "other_policy_exclusions"):
            failed = report(Category.NEWS, received=2, accepted=1, **{field: 1})
            result = aggregate(warning, failed)
            self.assertEqual(result.status, QualityStatus.FAIL)
            self.assertFalse(result.research_ready)

    def test_issue_severity_controls_readiness(self):
        optional = QualityIssue(code="MISSING_OPTIONAL_INDICATOR", message="Unavailable", subject="RATE")
        required = QualityIssue(code="MISSING_INDICATOR", message="Unavailable")
        self.assertEqual(optional.severity, IssueSeverity.WARNING)
        self.assertEqual(required.severity, IssueSeverity.ERROR)
        policy = QualityPolicy(optional_indicators=("RATE",))
        macro = report(Category.MACRO, issues=(optional,))
        with self.assertRaises(ValidationError):
            aggregate(macro)
        self.assertTrue(aggregate(macro, policy=policy).research_ready)
        missing = report(Category.MACRO, issues=(optional, required))
        self.assertFalse(aggregate(missing, policy=policy).research_ready)

    def test_reject_overrides_and_mutation(self):
        result = aggregate(report(received=1, accepted=0, invalid=1))
        for extra in ({"research_ready": True}, {"status": "PASS"}, {"totals": {}}):
            with self.assertRaises(ValidationError):
                DataQualityReport(window=WINDOW, categories=result.categories, **extra)
        with self.assertRaises(ValidationError):
            QualityIssue(code="SOURCE_MISMATCH", message="Invalid source", severity="INFO")
        with self.assertRaises(ValidationError):
            result.categories[0].counts.invalid = 0
        self.assertFalse(result.model_dump(mode="json")["research_ready"])

    def test_stable_serialization_and_round_trip(self):
        issues = tuple(QualityIssue(code="MISSING_INSTRUMENT", message="Missing", subject=s)
                       for s in ("B", "A"))
        first = aggregate(report(issues=issues))
        other = aggregate(report(issues=issues[::-1]))
        second = DataQualityReport(window=WINDOW, categories=other.categories[::-1])
        self.assertEqual(first.model_dump_json(), second.model_dump_json())
        self.assertEqual(DataQualityReport.model_validate_json(
            first.model_dump_json(round_trip=True)), first)
