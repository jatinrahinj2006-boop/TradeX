"""Research handoff with the real quality pipeline and no database connections."""
from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
from datetime import UTC
from decimal import Decimal
import unittest
from unittest.mock import patch
from uuid import UUID

from pydantic import ValidationError

from app.data import quality_service as quality
from app.data.providers.sample import build_sample_registry
from app.db.connection import DatabaseUnavailable
from app.repositories import research_repository as repo
from app.schemas.quality import QualityStatus
from app.schemas.research import ResearchRun
from app.schemas.research_data import ResearchDataContext
from app.services import research_data_service as preparation, research_service
from app.workflows.state_machine import InvalidTransition, RunStatus as S
from tests.test_data_contracts import BAR, LATER, MACRO, NEWS, PORTFOLIO, POSITION, SOURCE
from tests.test_quality_service import NAMES, SLOT, batches, scope
from tests.test_sample_providers import ACCOUNT, ASSETS, PROVIDERS, records, window

RUN_ID = UUID(int=71)
VERSION = 3


class PreparationTests(unittest.TestCase):
    def setUp(self):
        self.run_row = ResearchRun(
            run_id=RUN_ID, objective="Investigate historical signals", universe=["ASSET_A"],
            timeframe="1h", started_at=LATER, status=S.COLLECTING, context_version=VERSION,
        )
        self.get = self.enterContext(patch.object(repo, "get", return_value=self.run_row))
        self.transition = self.enterContext(patch.object(repo, "transition", wraps=repo.transition))
        self.query = self.enterContext(patch.object(repo, "_query", return_value=self.run_row.model_copy(
            update={"status": S.RESEARCHING})))
        self.evaluate = self.enterContext(patch.object(
            quality, "evaluate_data_quality", wraps=quality.evaluate_data_quality))
        self.gate = self.enterContext(patch.object(
            quality, "require_research_ready", wraps=quality.require_research_ready))

    def prepare(self, request=None, version=VERSION, **changes):
        return preparation.prepare_research_data(
            RUN_ID, request or scope(), expected_context_version=version, **(batches() | changes),
        )

    def reject_before_processing(self, error, **kwargs):
        def untouched():
            self.fail("Scope rejection must precede iteration")
            yield BAR

        with self.assertRaises(error):
            self.prepare(market_records=untouched(), **kwargs)
        self.evaluate.assert_not_called()
        self.gate.assert_not_called()
        self.transition.assert_not_called()

    def test_missing_run(self):
        self.get.return_value = None
        self.reject_before_processing(research_service.RunNotFound)

    def test_only_collecting(self):
        for status in S:
            if status != S.COLLECTING:
                with self.subTest(status=status):
                    self.run_row.status = status
                    self.reject_before_processing(InvalidTransition)

    def test_stale_version(self):
        self.reject_before_processing(repo.ResearchConflict, version=VERSION - 1)

    def test_invalid_versions(self):
        for value in (True, 0, -1, 3.0, "3"):
            with self.subTest(value=value):
                self.reject_before_processing(ValueError, version=value)

    def test_missing_and_extra_instruments(self):
        self.run_row.universe = list(ASSETS)
        for names in (["ASSET_A"], [*ASSETS, "EXTRA"], ["ASSET_B", "C"]):
            with self.subTest(names=names):
                self.reject_before_processing(ValueError, request=scope(instruments=names))

    def test_timeframe_mismatch(self):
        self.reject_before_processing(ValueError, request=scope(timeframe="1d"))

    def test_unsupported_mode_even_on_unchecked_copy(self):
        request = scope()
        bad = request.window.model_copy(update={"data_mode": "REAL"})
        self.reject_before_processing(ValidationError, request=request.model_copy(update={"window": bad}))

    def test_pass_binds_exact_bundle_and_original_version(self):
        result = self.prepare()
        self.get.assert_called_once_with(RUN_ID)
        self.evaluate.assert_called_once()
        self.gate.assert_called_once_with(result.quality)
        self.assertEqual(result.quality.report.status, QualityStatus.PASS)
        self.assertEqual((result.run_id, result.context_version), (RUN_ID, VERSION))
        context = result.context
        self.assertEqual((context.run_id, context.context_version), (RUN_ID, VERSION))
        self.assertEqual(context.objective, self.run_row.objective)
        self.assertIs(context.bundle, result.quality.bundle)
        self.transition.assert_called_once_with(self.run_row, S.RESEARCHING)
        self.assertIs(self.transition.call_args.args[0], self.run_row)
        self.assertEqual(self.query.call_args.args[1], ("RESEARCHING", 0, RUN_ID, "COLLECTING", VERSION))

    def test_gate_precedes_transition(self):
        sequence = []
        gate = quality.DataNotResearchReadyError("inconsistent gate")
        self.gate.side_effect = gate
        self.transition.side_effect = lambda *_: sequence.append("transition")
        with self.assertRaises(quality.DataNotResearchReadyError):
            self.prepare()
        self.gate.assert_called_once()
        self.assertEqual(sequence, [])

    def test_forward_single_use_inputs(self):
        class Once:
            used = False

            def __init__(self, values):
                self.values = values

            def __iter__(self):
                if self.used:
                    raise AssertionError("Repeated iteration")
                self.used = True
                return iter(self.values)

        inputs = {key: Once(rows) for key, rows in batches().items()}
        inputs["expected_bars"] = Once([SLOT])
        result = self.prepare(**inputs)
        self.assertEqual(self.evaluate.call_args.args[0], scope())
        for name, value in inputs.items():
            self.assertIs(self.evaluate.call_args.kwargs[name], value)
            self.assertTrue(value.used)
        self.assertEqual(result.quality.market.diagnostics[0].covered, 1)
        self.assertIsNotNone(result.context)

    def test_warning(self):
        result = self.prepare(market_records=[BAR, BAR])
        self.assertEqual(result.quality.report.status, QualityStatus.WARNING)
        self.assertEqual(len(result.context.bundle.market), 1)
        self.transition.assert_called_once()

    def test_empty_news(self):
        self.assertEqual(self.prepare(news_records=iter(())).context.bundle.news, ())
        self.transition.assert_called_once()

    def test_individual_failures_preserve_diagnostics_only(self):
        for name in NAMES:
            with self.subTest(category=name):
                inputs = batches()
                inputs[name+"_records"].append({})
                with patch.object(preparation, "ResearchDataContext") as constructor:
                    result = self.prepare(**inputs)
                    constructor.assert_not_called()
                self.assertIsNone(result.context)
                self.assertIsNone(result.quality.bundle)
                self.assertEqual(result.quality.report.totals.invalid, 1)
                self.assertEqual(len(getattr(result.quality, name).resolution.records), 1)
                self.assertIs(self.gate.call_args.args[0], result.quality)
        self.assertEqual(self.gate.call_count, 4)
        self.assertEqual(self.evaluate.call_count, 4)
        self.transition.assert_not_called()

    def test_simultaneous_failures(self):
        result = self.prepare(
            expected_bars=[SLOT | dict(bar_open_at="2025-03-01T09:01:00Z")],
            news_records=[{}], macro_records=[MACRO, MACRO | dict(revision_number=1, unit="other")],
            portfolio_records=[PORTFOLIO | dict(positions=[POSITION | dict(currency="EUR")])],
        )
        self.assertTrue(all(c.status == QualityStatus.FAIL for c in result.quality.report.categories))
        self.assertIsNone(result.context)
        self.assertEqual(result.quality.report.totals.conflicts, 2)
        self.transition.assert_not_called()

    def test_required_macro_and_nav_failures(self):
        result = self.prepare(scope(indicators=["SAMPLE_RATE", "OTHER"]),
                              portfolio_records=[PORTFOLIO | dict(net_asset_value="0")])
        self.assertEqual(result.quality.macro.diagnostics.missing_required, ("OTHER",))
        self.assertEqual(result.quality.portfolio.report.counts.invalid, 1)
        self.assertIsNone(result.context)
        self.transition.assert_not_called()

    def test_wrong_source(self):
        result = self.prepare(news_records=[NEWS | dict(source_id=UUID(int=72))])
        self.assertIsNone(result.context)
        self.transition.assert_not_called()

    def test_historical_exclusions_and_macro_selection(self):
        inputs = batches()
        for rows in inputs.values():
            rows.extend([rows[0] | dict(available_at=LATER, revision_number=3),
                         dict(available_at="2025-02-01T00:00:00Z")])
        inputs["macro_records"].append(MACRO | dict(revision_number=1))
        result = self.prepare(**inputs)
        bundle = result.context.bundle
        self.assertLess(bundle.request.window.as_of, self.run_row.started_at)
        self.assertEqual(bundle.request.window, scope().window)
        self.assertEqual([row.revision_number for row in bundle.macro], [2])
        counts = result.quality.report.totals
        self.assertEqual((counts.future_excluded, counts.before_window_excluded,
                          counts.superseded_revisions), (4, 4, 1))
        bar = bundle.market[0]
        self.assertEqual((bar.source_id, bar.source_reference), (SOURCE, BAR["source_reference"]))
        self.assertEqual(bar.close_price.as_tuple(), Decimal(BAR["close_price"]).as_tuple())
        self.assertIs(bar.available_at.tzinfo, UTC)

    def test_immutable_deterministic_context(self):
        inputs = batches()
        inputs["news_records"].append(NEWS | dict(source_reference="second"))
        original = deepcopy(inputs)
        first = self.prepare(**inputs)
        second = self.prepare(**{key: reversed(rows) for key, rows in inputs.items()})
        self.assertEqual(first, second)
        self.assertEqual(inputs, original)
        with self.assertRaises(FrozenInstanceError):
            first.context = None
        with self.assertRaises(ValidationError):
            first.context.objective = "Changed"
        with self.assertRaises(ValidationError):
            first.context.bundle.market[0].volume = 0

    def test_invalid_context_contract(self):
        context = self.prepare().context
        failed = self.prepare(news_records=[{}]).quality
        bad = context.bundle.model_copy(update={"quality_report": failed.report})
        for change in (dict(run_id="bad"), dict(context_version=0), dict(context_version=True),
                       dict(objective=" "), dict(bundle=bad), dict(bundle=None)):
            with self.subTest(field=next(iter(change))), self.assertRaises(ValidationError):
                ResearchDataContext(**(dict(context) | change))

    def test_generic_bypass_rejected(self):
        with self.assertRaises(InvalidTransition):
            research_service.transition_run(RUN_ID, S.RESEARCHING)
        self.transition.assert_not_called()

    def test_generic_other_transition(self):
        self.run_row.status = S.CREATED
        self.query.return_value = self.run_row.model_copy(update={"status": S.COLLECTING})
        result = research_service.transition_run(RUN_ID, S.COLLECTING)
        self.assertEqual(result.status, S.COLLECTING)
        self.transition.assert_called_once_with(self.run_row, S.COLLECTING)

    def test_concurrent_change(self):
        self.query.return_value = None
        with self.assertRaises(repo.ResearchConflict):
            self.prepare()
        self.get.assert_called_once_with(RUN_ID)
        self.gate.assert_called_once()
        self.transition.assert_called_once_with(self.run_row, S.RESEARCHING)

    def test_database_failure_propagates(self):
        self.query.side_effect = DatabaseUnavailable()
        with self.assertRaises(DatabaseUnavailable):
            self.prepare()
        self.get.assert_called_once_with(RUN_ID)
        self.transition.assert_called_once()

    def test_evaluation_failure_does_not_transition(self):
        self.evaluate.side_effect = RuntimeError("processing failed")
        with self.assertRaises(RuntimeError):
            self.prepare()
        self.gate.assert_not_called()
        self.transition.assert_not_called()

    def test_sample_providers_and_reordered_universe(self):
        bars, news, macro, portfolio = records(build_sample_registry())
        self.run_row.universe = list(reversed(ASSETS))
        self.run_row.timeframe = "1d"
        request = scope(window=window(), instruments=ASSETS, timeframe="1d",
                        indicators=["SAMPLE_RATE", "SAMPLE_INFLATION"], portfolio_reference=ACCOUNT,
                        **{name+"_source_id": cls.source_id for name, cls in zip(NAMES, PROVIDERS)})
        result = self.prepare(request, market_records=bars, news_records=news,
                              macro_records=macro, portfolio_records=portfolio)
        self.assertTrue(result.quality.research_ready)
        self.assertIs(result.context.bundle, result.quality.bundle)
        for name, provider in zip(NAMES, PROVIDERS):
            rows = getattr(result.context.bundle, name)
            self.assertTrue(rows)
            self.assertTrue(all(row.source_id == provider.source_id for row in rows))
        self.transition.assert_called_once_with(self.run_row, S.RESEARCHING)
