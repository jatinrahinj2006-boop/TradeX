"""Offline end-to-end quality gate tests."""
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
from datetime import UTC
from decimal import Decimal
import unittest
from unittest.mock import patch
from uuid import UUID

from pydantic import ValidationError

from app.data import coverage, portfolio_validation
from app.data.providers.sample import build_sample_registry
from app.data.quality_service import (
    DataNotResearchReadyError, evaluate_data_quality, require_research_ready,
)
from app.data.registry import Category
from app.schemas.quality import QualityPolicy, QualityStatus
from app.schemas.quality_service import DataQualityRequest, ResearchReadyDataBundle
from tests.test_data_contracts import BAR, END, LATER, MACRO, NEWS, PORTFOLIO, POSITION, SOURCE, START
from tests.test_sample_providers import ACCOUNT, ASSETS, PROVIDERS, records, window

WINDOW = dict(range_start=START, as_of=END, data_mode="SAMPLE")
NAMES = ("market", "news", "macro", "portfolio")
ROWS = dict(zip(NAMES, (BAR, NEWS, MACRO, PORTFOLIO)))
SLOT = dict(instrument="ASSET_A", timeframe="1h", bar_open_at=START,
            bar_close_at=END, expected_available_at=END)


def scope(**changes):
    fields = dict(window=WINDOW, instruments=["ASSET_A"], timeframe="1h",
                  indicators=["SAMPLE_RATE"], portfolio_reference="SAMPLE_01",
                  **{name + "_source_id": SOURCE for name in NAMES})
    return DataQualityRequest(**(fields | changes))


def batches():
    return {name + "_records": [deepcopy(row)] for name, row in ROWS.items()}


def evaluate(request=None, **changes):
    return evaluate_data_quality(request or scope(), **(batches() | changes))


class RequestTests(unittest.TestCase):
    def test_canonical_scope(self):
        request = scope(instruments=[" B ", "A", "B"], indicators=["Z", "A", "Z"])
        self.assertEqual(request.instruments, ("A", "B"))
        self.assertEqual(request.indicators, ("A", "Z"))
        self.assertEqual(request.adjustment_type, "RAW")
        self.assertIs(request.window.as_of.tzinfo, UTC)

    def test_bad_scope(self):
        for change in [dict(instruments=[]), dict(indicators=[]), dict(instruments=[" "]),
                       dict(timeframe="x"*51), dict(portfolio_reference=""), dict(region=" "),
                       dict(adjustment_type=""), dict(extra=True), dict(policy={"portfolio_tolerance": 0.1})]:
            with self.subTest(change=change), self.assertRaises(ValidationError):
                scope(**change)

    def test_explicit_sources(self):
        for name in NAMES:
            key = name + "_source_id"
            values = dict(scope())
            del values[key]
            with self.assertRaises(ValidationError):
                DataQualityRequest(**values)
            with self.assertRaises(ValidationError):
                scope(**{key: "invalid"})

    def test_invalid_windows(self):
        for change in [dict(as_of=START[:-1]), dict(data_mode="REAL"), dict(range_start=LATER),
                       dict(as_of=END[:-1]+".0000001Z")]:
            with self.assertRaises(ValidationError):
                scope(window=WINDOW | change)

    def test_revalidate_unchecked_request(self):
        with self.assertRaises(ValidationError):
            evaluate(scope().model_copy(update={"instruments": ()}))

    def test_batch_shapes(self):
        for key in (*batches(), "expected_bars"):
            for value in ({}, "", b"", bytearray(), 42):
                with self.subTest(key=key, value=value), self.assertRaises(TypeError):
                    evaluate(**{key: value})

    def test_invalid_schedule_propagates(self):
        with self.assertRaises(ValueError):
            evaluate(expected_bars=[SLOT, SLOT])


class ServiceTests(unittest.TestCase):
    def test_calls_once_shared_scope_and_original_diagnostics(self):
        targets = [(coverage, "evaluate_market_coverage"), (coverage, "evaluate_news_coverage"),
                   (coverage, "evaluate_macro_coverage"),
                   (portfolio_validation, "validate_portfolio_snapshots")]
        original = evaluate()
        with ExitStack() as stack:
            calls = [stack.enter_context(patch.object(module, fn, return_value=getattr(original, name)))
                     for name, (module, fn) in zip(NAMES, targets)]
            result = evaluate()
        for name, call in zip(NAMES, calls):
            call.assert_called_once()
            self.assertIs(call.call_args.args[1], result.request.window)
            self.assertEqual(call.call_args.kwargs["source_id"], SOURCE)
            self.assertIs(getattr(result, name), getattr(original, name))
        for call in calls[2:]:
            self.assertIs(call.call_args.kwargs["policy"], result.request.policy)

    def test_one_traversal(self):
        class Once:
            used = False

            def __init__(self, rows):
                self.rows = rows

            def __iter__(self):
                if self.used:
                    raise AssertionError("Repeated iteration")
                self.used = True
                return iter(self.rows)

        args = {key: Once(rows) for key, rows in batches().items()}
        result = evaluate(**args, expected_bars=(slot for slot in [SLOT]))
        self.assertTrue(all(value.used for value in args.values()))
        self.assertEqual(result, evaluate(expected_bars=[SLOT]))

    def test_iterator_failure_propagates(self):
        def broken():
            yield NEWS
            raise RuntimeError("broken input")

        with self.assertRaisesRegex(RuntimeError, "broken input"):
            evaluate(news_records=broken())

    def test_internal_error_propagates(self):
        with patch.object(coverage, "evaluate_macro_coverage", side_effect=RuntimeError("internal")):
            with self.assertRaisesRegex(RuntimeError, "internal"):
                evaluate()

    def test_success(self):
        result = evaluate()
        self.assertEqual(result.report.status, QualityStatus.PASS)
        self.assertEqual(tuple(c.category for c in result.report.categories), tuple(Category))
        bundle = require_research_ready(result)
        self.assertIs(bundle, result.bundle)
        self.assertEqual(bundle.quality_report, result.report)
        for name in NAMES:
            self.assertEqual(getattr(bundle, name), getattr(result, name).usable_records)

    def test_empty_news(self):
        result = evaluate(news_records=[])
        self.assertTrue(result.research_ready)
        self.assertEqual(result.bundle.news, ())
        self.assertEqual(result.report.totals.received, 3)

    def test_warning_duplicate(self):
        result = evaluate(market_records=[BAR, BAR])
        self.assertEqual(result.report.status, QualityStatus.WARNING)
        self.assertEqual(len(require_research_ready(result).market), 1)
        self.assertEqual(result.report.totals.duplicates, 1)

    def test_optional_indicator_warning(self):
        request = scope(indicators=["SAMPLE_RATE", "OPT"], policy=QualityPolicy(optional_indicators=["OPT"]))
        result = evaluate(request)
        self.assertEqual(result.report.status, QualityStatus.WARNING)
        self.assertTrue(result.research_ready)
        self.assertEqual(result.macro.diagnostics.missing_optional, ("OPT",))

    def test_each_failure_blocks_with_surviving_records(self):
        for name, row in ROWS.items():
            with self.subTest(category=name):
                result = evaluate(**{name+"_records": [row, {}]})
                self.assertIsNone(result.bundle)
                self.assertFalse(result.research_ready)
                self.assertEqual(result.report.totals.accepted, 4)
                self.assertEqual(result.report.totals.invalid, 1)
                self.assertEqual(len(getattr(result, name).resolution.records), 1)
                self.assertIsNone(getattr(result, name).usable_records)
                with self.assertRaises(DataNotResearchReadyError):
                    require_research_ready(result)

    def test_multiple_failures(self):
        result = evaluate(market_records=[], news_records=[{}], macro_records=[],
                          portfolio_records=[PORTFOLIO | dict(net_asset_value="0")])
        self.assertTrue(all(c.status == QualityStatus.FAIL for c in result.report.categories))
        self.assertEqual(result.report.totals.invalid, 2)
        self.assertIsNone(result.bundle)
        self.assertEqual(len(result.portfolio.diagnostics), 1)

    def test_missing_market_slot_blocks_despite_accepted_row(self):
        result = evaluate(expected_bars=[SLOT | dict(bar_open_at="2025-03-01T09:01:00Z")])
        self.assertIsNone(result.bundle)
        self.assertEqual(result.report.totals.received, 4)
        self.assertEqual(result.report.totals.accepted, 4)
        self.assertEqual(result.market.diagnostics[0].covered, 0)

    def test_missing_required_indicator(self):
        result = evaluate(scope(indicators=["SAMPLE_RATE", "OTHER"]))
        self.assertEqual(result.macro.diagnostics.missing_required, ("OTHER",))
        self.assertIsNone(result.bundle)

    def test_compromised_macro_family(self):
        result = evaluate(macro_records=[MACRO, MACRO | dict(revision_number=1, unit="different")])
        self.assertEqual(result.report.totals.conflicts, 2)
        self.assertEqual(result.macro.resolution.records, ())
        self.assertIsNone(result.bundle)

    def test_currency_and_multiple_position_errors(self):
        bad = POSITION | dict(market_value="90", currency="EUR")
        result = evaluate(portfolio_records=[PORTFOLIO | dict(positions=[bad, bad])])
        self.assertIsNone(result.bundle)
        self.assertEqual(result.report.totals.other_policy_exclusions, 1)
        self.assertEqual(result.report.totals.invalid, 0)
        self.assertIsNone(result.portfolio.diagnostics[0].nav_from_reported)

    def test_source_isolation(self):
        for name in NAMES:
            with self.subTest(name=name):
                result = evaluate(scope(**{name+"_source_id": UUID(int=123)}))
                self.assertIsNone(result.bundle)
                self.assertEqual(result.report.totals.other_policy_exclusions, 1)

    def test_cutoff_and_pre_window_all_categories(self):
        args = batches()
        for rows in args.values():
            rows.extend([rows[0] | dict(available_at=LATER, revision_number=3),
                         dict(available_at="2025-03-01T08:59:59Z")])
        result = evaluate(**args)
        baseline = evaluate()
        for name in NAMES:
            self.assertEqual(getattr(result.bundle, name), getattr(baseline.bundle, name))
        counts = result.report.totals
        self.assertEqual((counts.received, counts.future_excluded, counts.before_window_excluded,
                          counts.accepted, counts.invalid), (12, 4, 4, 4, 0))
        self.assertEqual(result.bundle.macro[0].revision_number, 2)

    def test_inclusive_start_and_offset_cutoff(self):
        bounds = WINDOW | dict(as_of="2025-03-01T15:30:00+05:30")
        result = evaluate(scope(window=bounds), news_records=[NEWS | dict(available_at=START)])
        self.assertEqual(result.bundle.news[0].available_at, result.request.window.range_start)
        self.assertEqual(result.bundle.market[0].available_at, result.request.window.as_of)

    def test_accounting_and_permutations(self):
        args = batches()
        args["market_records"].append(BAR)
        args["macro_records"].append(MACRO | dict(revision_number=1))
        args["portfolio_records"].append(PORTFOLIO | dict(as_of=END, source_reference="second"))
        result = evaluate(**args)
        self.assertEqual(result, evaluate(**{k: reversed(v) for k, v in args.items()}))
        totals = result.report.totals
        self.assertEqual((totals.received, totals.accepted, totals.duplicates,
                          totals.superseded_revisions), (7, 5, 1, 1))
        self.assertEqual(len(result.bundle.portfolio), 2)
        for field, count in totals:
            self.assertEqual(count, sum(getattr(c.counts, field) for c in result.report.categories))

    def test_sample_registry(self):
        market, news, macro, portfolio = records(build_sample_registry())
        request = scope(window=window(), instruments=ASSETS, timeframe="1d",
                        indicators=["SAMPLE_RATE", "SAMPLE_INFLATION"], portfolio_reference=ACCOUNT,
                        **{k+"_source_id": cls.source_id for k, cls in zip(NAMES, PROVIDERS)})
        result = evaluate(request, market_records=market, news_records=news,
                          macro_records=macro, portfolio_records=portfolio)
        self.assertTrue(result.research_ready)
        self.assertGreater(result.report.totals.superseded_revisions, 0)
        self.assertEqual(result.report.totals.received, sum(map(len, (market, news, macro, portfolio))))
        for name, provider in zip(NAMES, PROVIDERS):
            group = getattr(result.bundle, name)
            self.assertTrue(group)
            self.assertTrue(all(row.source_id == provider.source_id for row in group))


class BundleTests(unittest.TestCase):
    def setUp(self):
        self.result = evaluate()
        self.bundle = self.result.bundle

    def reject(self, **changes):
        with self.assertRaises(ValidationError):
            ResearchReadyDataBundle(**(dict(self.bundle) | changes))

    def test_failed_report_even_when_counts_match(self):
        failed = evaluate(news_records=[NEWS, {}])
        self.reject(quality_report=failed.report)

    def test_window_mismatch(self):
        self.reject(request=scope(window=WINDOW | dict(as_of=LATER)))

    def test_policy_mismatch(self):
        self.reject(request=scope(policy=QualityPolicy(portfolio_tolerance="0")))

    def test_accepted_count_mismatch(self):
        for name in NAMES:
            with self.subTest(category=name):
                self.reject(**{name: ()})

    def test_wrong_source(self):
        for name in NAMES:
            with self.subTest(category=name):
                self.reject(request=scope(**{name+"_source_id": UUID(int=999)}))

    def test_outside_window(self):
        self.reject(market=[BAR | dict(available_at=LATER)])
        self.reject(news=[NEWS | dict(available_at="2025-02-28T12:00:00Z",
                                     published_at="2025-02-28T11:00:00Z")])

    def test_wrong_scope(self):
        for change in [dict(instruments=["B"]), dict(timeframe="1d"), dict(adjustment_type="OTHER"),
                       dict(region="OTHER"), dict(indicators=["B"]), dict(portfolio_reference="B")]:
            with self.subTest(change=change):
                self.reject(request=scope(**change))

    def test_immutable(self):
        with self.assertRaises(FrozenInstanceError):
            self.result.bundle = None
        with self.assertRaises(ValidationError):
            self.bundle.market = ()
        with self.assertRaises(ValidationError):
            self.bundle.market[0].close_price = Decimal(0)
        with self.assertRaises(ValidationError):
            self.bundle.request.timeframe = "1d"

    def test_input_ownership_and_precision(self):
        args = batches()
        original = deepcopy(args)
        result = evaluate(**args)
        self.assertEqual(original, args)
        args["news_records"][0]["instruments"].clear()
        args["portfolio_records"][0]["positions"].clear()
        self.assertEqual(result, self.result)
        bar = result.bundle.market[0]
        self.assertEqual(bar.source_reference, BAR["source_reference"])
        self.assertEqual(bar.close_price.as_tuple(), Decimal(BAR["close_price"]).as_tuple())
        self.assertIs(bar.available_at.tzinfo, UTC)

    def test_inconsistent_service_result(self):
        failed = evaluate(news_records=[{}])
        for result in [replace(self.result, bundle=None), replace(failed, bundle=self.bundle),
                       replace(self.result, request=scope(timeframe="1d"))]:
            with self.assertRaises(DataNotResearchReadyError):
                require_research_ready(result)

    def test_single_observation_is_not_a_batch(self):
        with self.assertRaises(TypeError):
            evaluate(news_records=self.bundle.news[0])
