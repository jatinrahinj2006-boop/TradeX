"""Offline arithmetic, policy and cross-category accounting."""
from copy import deepcopy
from dataclasses import FrozenInstanceError
from decimal import Decimal, localcontext
import unittest
from unittest.mock import patch

from app.data import duplicates
from app.data.coverage import (
    evaluate_macro_coverage, evaluate_market_coverage, evaluate_news_coverage,
)
from app.data.portfolio_validation import validate_portfolio_snapshot, validate_portfolio_snapshots
from app.data.providers.sample import build_sample_registry
from app.schemas.quality import DataQualityReport, IssueCode, QualityPolicy, QualityStatus
from tests.test_data_contracts import END, LATER, PORTFOLIO, POSITION, START
from tests.test_sample_providers import ACCOUNT, ASSETS, records, window

WINDOW = dict(range_start=START, as_of=END, data_mode="SAMPLE")
REFERENCE = PORTFOLIO["portfolio_reference"]


def validate(rows, tolerance="0.01"):
    return validate_portfolio_snapshots(rows, WINDOW, portfolio_reference=REFERENCE,
                                        policy=QualityPolicy(portfolio_tolerance=tolerance))


class PortfolioTests(unittest.TestCase):
    def test_single_uses_one_resolution_and_preserves_input(self):
        row = deepcopy(PORTFOLIO)
        with patch.object(duplicates, "resolve_portfolio_snapshots",
                          wraps=duplicates.resolve_portfolio_snapshots) as resolve:
            result = validate_portfolio_snapshot(row, WINDOW, portfolio_reference=REFERENCE)
        resolve.assert_called_once()
        self.assertEqual(row, PORTFOLIO)
        self.assertEqual(result, validate([row]))
        self.assertEqual(result.usable_records[0].net_asset_value, Decimal("55.10"))
        self.assertEqual(result.diagnostics[0].nav_from_calculated, Decimal("55.10"))
        with self.assertRaises(FrozenInstanceError):
            result.diagnostics = ()

    def test_cash_only(self):
        row = PORTFOLIO | dict(positions=[], net_asset_value="50.10")
        self.assertEqual(validate([row]).report.status, QualityStatus.PASS)
        self.assertIsNone(validate([PORTFOLIO | dict(positions=[])]).usable_records)

    def test_signed_fractional_and_repeated_positions(self):
        short = POSITION | dict(quantity="-0.25", market_value="-2.50")
        row = PORTFOLIO | dict(positions=[short, short, POSITION], net_asset_value="50.10")
        result = validate([row], "0")
        self.assertEqual(result.report.status, QualityStatus.PASS)
        self.assertEqual(result.diagnostics[0].calculated_values,
                         (Decimal("-2.50"), Decimal("-2.50"), Decimal("5")))

    def test_exact_tolerance_and_reported_nav(self):
        row = PORTFOLIO | dict(positions=[POSITION | dict(market_value="5.01")],
                               net_asset_value="55.12")
        result = validate([row])
        self.assertEqual(result.report.status, QualityStatus.PASS)
        self.assertEqual(result.diagnostics[0].nav_from_reported, Decimal("55.11"))
        self.assertEqual(len(validate([row], "0.00999").report.issues), 2)

    def test_precision_independent_of_global_context(self):
        price = "123456789012345678901234567890.123456789012345678"
        value = "61728394506172839450617283945.061728394506172839"
        row = PORTFOLIO | dict(positions=[POSITION | dict(market_price=price, market_value=value)],
                               net_asset_value=value, cash_balance="0")
        with localcontext() as ctx:
            ctx.prec = 3
            result = validate([row], "0")
            self.assertEqual(result.diagnostics[0].nav_from_calculated, Decimal(value))
            self.assertEqual(result.report.status, QualityStatus.PASS)
            self.assertIsNone(validate([row | dict(net_asset_value=value + "1")], "0").usable_records)
            self.assertEqual(ctx.prec, 3)

    def test_extreme_exponent_blocks_safely(self):
        result = validate([PORTFOLIO | dict(cash_balance="1E+100001")])
        self.assertEqual(result.report.counts.invalid, 1)
        self.assertIsNone(result.usable_records)

    def test_many_errors_classified_once_without_correction(self):
        bad = POSITION | dict(market_value="100")
        result = validate([PORTFOLIO | dict(positions=[bad, bad])])
        self.assertEqual(len(result.report.issues), 3)
        self.assertEqual(result.report.counts.invalid, 1)
        self.assertEqual(len(result.validation_exclusions), 1)
        self.assertIsNone(result.usable_records)
        self.assertEqual(result.resolution.records[0].positions[0].market_value, Decimal("100"))
        self.assertEqual(result.resolution.report.counts.accepted, 1)

    def test_currency_blocks_all_aggregation_even_with_position_failure(self):
        for value in ("5", "6"):
            foreign = POSITION | dict(currency="EUR", market_value=value)
            result = validate([PORTFOLIO | dict(positions=[POSITION, foreign])])
            check = result.diagnostics[0]
            self.assertIsNone(check.nav_from_reported)
            self.assertIsNone(check.nav_from_calculated)
            self.assertIsNone(result.usable_records)
            self.assertEqual(result.report.counts.other_policy_exclusions, 1)
            self.assertEqual(result.report.counts.invalid, 0)
            codes = {issue.code for issue in check.issues}
            self.assertIn(IssueCode.UNSUPPORTED_CURRENCY_COMBINATION, codes)
            self.assertNotIn(IssueCode.PORTFOLIO_NAV_MISMATCH, codes)

    def test_wrong_portfolio(self):
        result = validate([PORTFOLIO | dict(portfolio_reference="another")])
        self.assertEqual(result.report.counts.other_policy_exclusions, 1)
        self.assertEqual(result.diagnostics, ())
        self.assertIsNone(result.usable_records)

    def test_mixed_batch_accounting_and_determinism(self):
        rows = [PORTFOLIO, PORTFOLIO, PORTFOLIO | dict(available_at=LATER, cash_balance="bad"),
                PORTFOLIO | dict(available_at="2024-01-01T00:00:00Z"),
                PORTFOLIO | dict(positions=[{}]),
                PORTFOLIO | dict(source_reference="bad", as_of=END, net_asset_value="0"),
                PORTFOLIO | dict(portfolio_reference="other", source_reference="wrong")]
        result = validate(rows)
        self.assertEqual(result, validate(reversed(rows)))
        counts = result.report.counts
        self.assertEqual((counts.received, counts.accepted, counts.invalid, counts.duplicates,
                          counts.future_excluded, counts.before_window_excluded,
                          counts.other_policy_exclusions), (7, 1, 2, 1, 1, 1, 1))
        self.assertIsNone(result.usable_records)
        self.assertEqual(len(result.resolution.records), 3)
        self.assertTrue(set(result.resolution.report.issues) <= set(result.report.issues))

    def test_existing_failure_blocks_even_valid_survivor(self):
        result = validate([PORTFOLIO, {}])
        self.assertIsNone(result.usable_records)
        self.assertEqual(len(result.diagnostics), 1)
        self.assertEqual(result.report, result.resolution.report)

    def test_sample_categories_integrate_with_quality_report(self):
        bars, events, releases, snapshots = records(build_sample_registry())
        reports = (
            evaluate_market_coverage(bars, window(), instruments=ASSETS, timeframe="1d").report,
            evaluate_news_coverage(events, window(), instruments=ASSETS).report,
            evaluate_macro_coverage(releases, window(), indicators=["SAMPLE_RATE", "SAMPLE_INFLATION"]).report,
            validate_portfolio_snapshots(snapshots, window(), portfolio_reference=ACCOUNT).report,
        )
        report = DataQualityReport(window=window(), categories=reports)
        self.assertTrue(report.research_ready)
        self.assertEqual(report.totals.received, sum(map(len, (bars, events, releases, snapshots))))
        failed = DataQualityReport(window=window(), categories=(*reports[:-1], validate([]).report))
        self.assertFalse(failed.research_ready)
