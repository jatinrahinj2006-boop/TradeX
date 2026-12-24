"""Offline orchestration with deterministic fixtures and guarded repository doubles."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import UTC, datetime
from threading import Barrier, Lock
import traceback
import unittest
from unittest.mock import PropertyMock, patch
from uuid import UUID

from app.data import acquisition, quality_service
from app.data.registry import ProviderRegistry
from app.repositories import research_repository as runs, research_snapshot_repository as snapshots
from app.schemas.ingestion import DataMode
from app.schemas.quality import QualityStatus
from app.schemas.research import ResearchRun
from app.schemas.research_snapshot import StoredResearchSnapshot, serialize_snapshot, snapshot_digest
from app.services import research_service
from app.services.research_data_orchestrator import collect_and_prepare_research_data
from app.services.research_data_service import recover_research_data
from app.workflows.state_machine import InvalidTransition, RunStatus as S
from tests.test_acquisition import SwitchingNews, connectors, fallback_registry, sample_request
from tests.test_sample_providers import ASSETS, window

KEY = UUID(int=909)
SLOT = dict(instrument="ASSET_A", timeframe="1d", bar_open_at="2025-01-10T09:00:00Z",
            bar_close_at="2025-01-10T16:00:00Z", expected_available_at="2025-01-10T16:01:00Z")


def run_row(status=S.CREATED):
    return ResearchRun(run_id=KEY, status=status, context_version=2, objective="Synthetic research",
                       started_at=datetime(2026, 1, 1, tzinfo=UTC), universe=list(reversed(ASSETS)),
                       timeframe="1d")


class OrchestratorTests(unittest.TestCase):
    def setUp(self):
        self.registry, self.providers = connectors()
        self.market, self.news, self.macro, self.portfolio = self.providers
        self.request = sample_request()
        self.current = run_row()
        self.enterContext(patch("psycopg.connect", side_effect=AssertionError("Unexpected database access")))
        self.read = self.enterContext(patch.object(runs, "get", side_effect=lambda key: self.current))
        self.start = self.enterContext(patch.object(runs, "transition", side_effect=self.begin))
        self.save = self.enterContext(patch.object(snapshots, "save_and_transition", side_effect=self.finish))
        self.acquire = self.enterContext(patch.object(
            acquisition, "acquire_research_data", wraps=acquisition.acquire_research_data))
        self.evaluate = self.enterContext(patch.object(
            quality_service, "evaluate_data_quality", wraps=quality_service.evaluate_data_quality))
        self.gate = self.enterContext(patch.object(
            quality_service, "require_research_ready", wraps=quality_service.require_research_ready))

    def begin(self, run, target):
        self.assertIs(run, self.current)
        self.assertEqual((run.status, target), (S.CREATED, S.COLLECTING))
        self.current = run.model_copy(update={"status": target})
        return self.current

    def finish(self, run, snapshot):
        if run != self.current:
            raise runs.ResearchConflict()
        self.assertEqual(run.status, S.COLLECTING)
        self.assertTrue(snapshot.matches_run(run))
        self.current = run.model_copy(update={"status": S.RESEARCHING})
        return self.current

    def collect(self, version=2, **kwargs):
        return collect_and_prepare_research_data(
            KEY, self.request, registry=self.registry, expected_context_version=version, **kwargs,
        )

    def reject(self, exception, **kwargs):
        with patch.object(self.registry, "resolve") as resolve, self.assertRaises(exception):
            self.collect(**kwargs)
        resolve.assert_not_called()
        for fn in (self.start, self.acquire, self.evaluate, self.gate, self.save):
            fn.assert_not_called()

    def test_created_to_researching(self):
        initial = self.current
        result = self.collect()
        self.read.assert_called_once_with(KEY)
        self.start.assert_called_once_with(initial, S.COLLECTING)
        self.acquire.assert_called_once()
        self.evaluate.assert_called_once()
        self.gate.assert_called_once_with(result.quality)
        self.save.assert_called_once()
        self.assertEqual(self.current.status, S.RESEARCHING)
        self.assertIs(result.context.bundle, result.quality.bundle)
        self.assertEqual(result.context.context_version, 2)

    def test_collecting_original_run_no_transition_or_reread(self):
        original = self.current = run_row(S.COLLECTING)
        self.collect()
        self.read.assert_called_once()
        self.start.assert_not_called()
        self.assertIs(self.save.call_args.args[0], original)

    def test_missing_run(self):
        self.current = None
        self.reject(research_service.RunNotFound)

    def test_disallowed_states(self):
        for status in set(S) - {S.CREATED, S.COLLECTING}:
            with self.subTest(status=status):
                self.current = run_row(status)
                self.reject(InvalidTransition)

    def test_version_guard(self):
        self.reject(runs.ResearchConflict, version=1)
        self.reject(ValueError, version=True)

    def test_universe_mismatch(self):
        for names in [ASSETS[:1], (*ASSETS, "EXTRA")]:
            self.request = sample_request(instruments=names)
            self.reject(ValueError)

    def test_timeframe_mismatch(self):
        self.request = sample_request(timeframe="1h")
        self.reject(ValueError)

    def test_invalid_mode(self):
        bad = self.request.window.model_copy(update={"data_mode": DataMode.REAL})
        self.request = self.request.model_copy(update={"window": bad})
        self.reject(ValueError)

    def test_invalid_schedules_before_transition(self):
        self.reject(TypeError, expected_bars={})
        self.reject(ValueError, expected_bars=iter([SLOT, SLOT]))
        self.reject(ValueError, expected_bars=[SLOT | dict(instrument="OTHER")])

    def test_schedule_generator(self):
        result = self.collect(expected_bars=(s for s in [SLOT]))
        self.assertEqual(result.quality.market.diagnostics[0].covered, 1)
        self.assertTrue(result.quality.research_ready)

    def test_metadata_failure_blocks_preparation_until_explicit_retry(self):
        broken = PropertyMock(side_effect=AttributeError("private-marker"))
        with patch.object(type(self.news), "category", broken):
            with self.assertRaises(acquisition.DataAcquisitionError) as err:
                self.collect()
        self.assertNotIn("private-marker", str(err.exception))
        self.assertEqual(self.current.status, S.COLLECTING)
        collecting = self.current
        for fn in (self.evaluate, self.gate, self.save):
            fn.assert_not_called()
        self.assertIsNotNone(self.collect().context)
        self.start.assert_called_once()
        self.assertEqual(self.acquire.call_count, 2)
        for fn in (self.evaluate, self.gate, self.save):
            fn.assert_called_once()
        self.assertIs(self.save.call_args.args[0], collecting)
        self.assertEqual(self.current.status, S.RESEARCHING)

    def _check_failed_getter_after_fetch(self, field):
        self.registry, news = fallback_registry(self.providers)
        news.fail_after_fetch = field
        try:
            self.collect()
        except acquisition.DataAcquisitionError as exc:
            self.assertEqual(exc.category, news.category)
            self.assertEqual(exc.reason, "provider verification failed")
            self.assertNotIn("synthetic-private-marker", str(exc))
            self.assertNotIn("synthetic-private-marker", traceback.format_exc())
        else:
            self.fail("Post-fetch metadata failure reached preparation")
        self._assert_blocked_then_retry(news)

    def _assert_blocked_then_retry(self, news):
        self.assertEqual(news.fetches, 1)
        self.assertEqual(self.current.status, S.COLLECTING)
        collecting = self.current
        for fn in (self.evaluate, self.gate, self.save):
            fn.assert_not_called()

        news.reset_metadata()
        self.assertIsNotNone(self.collect().context)
        self.assertEqual(news.fetches, 2)
        self.start.assert_called_once()
        for fn in (self.evaluate, self.gate, self.save):
            fn.assert_called_once()
        self.assertIs(self.save.call_args.args[0], collecting)
        self.assertEqual(self.current.status, S.RESEARCHING)

    def test_post_fetch_source_id_fallback_blocks_preparation_until_retry(self):
        self._check_failed_getter_after_fetch("source_id")

    def test_post_fetch_data_mode_fallback_blocks_preparation_until_retry(self):
        self._check_failed_getter_after_fetch("data_mode")

    def _check_public_change_during_fetch(self, field, value):
        self.registry, news = fallback_registry(self.providers, SwitchingNews)
        original = getattr(news, field)
        news.change_during_fetch = (field, value)
        with self.assertRaises(acquisition.DataAcquisitionError) as err:
            self.collect()
        self.assertEqual(err.exception.category, news.category)
        self.assertEqual(err.exception.reason, "provider mismatch")
        self.assertEqual(object.__getattribute__(news, field), original)
        self.assertEqual(getattr(news, field), value)
        self._assert_blocked_then_retry(news)

    def test_public_source_change_during_fetch_blocks_preparation_until_retry(self):
        self._check_public_change_during_fetch("source_id", UUID(int=901))

    def test_public_mode_change_during_fetch_blocks_preparation_until_retry(self):
        self._check_public_change_during_fetch("data_mode", DataMode.REAL)

    def test_provider_failure_then_explicit_retry(self):
        with patch.object(self.news, "fetch_events", side_effect=RuntimeError("provider failed")):
            with self.assertRaises(acquisition.DataAcquisitionError):
                self.collect()
        self.assertEqual(self.current.status, S.COLLECTING)
        self.evaluate.assert_not_called()
        self.save.assert_not_called()
        self.assertIsNotNone(self.collect().context)
        self.start.assert_called_once()
        self.save.assert_called_once()
        self.assertEqual(self.acquire.call_count, 2)

    def test_malformed_response_blocks_quality(self):
        with patch.object(self.news, "fetch_events", return_value=None):
            with self.assertRaises(acquisition.DataAcquisitionError):
                self.collect()
        self.evaluate.assert_not_called()
        self.save.assert_not_called()
        self.assertEqual(self.current.status, S.COLLECTING)

    def test_valid_empty_news(self):
        with patch.object(self.news, "fetch_events", return_value=()):
            self.assertEqual(self.collect().context.bundle.news, ())

    def test_warning_preserves_gate(self):
        self.request = sample_request(indicators=[*self.request.indicators, "OPTIONAL"],
                                      policy={"optional_indicators": ["OPTIONAL"]})
        result = self.collect()
        self.assertEqual(result.quality.report.status, QualityStatus.WARNING)
        self.assertIsNotNone(result.context)
        self.save.assert_called_once()

    def test_multiple_category_failures(self):
        with patch.object(self.market, "fetch_bars", return_value=()), \
             patch.object(self.news, "fetch_events", return_value=({},)), \
             patch.object(self.macro, "fetch_observations", return_value=()):
            result = self.collect()
        self.assertIsNone(result.context)
        self.assertEqual(result.quality.news.report.counts.invalid, 1)
        self.assertEqual(len(result.quality.macro.diagnostics.missing_required), 2)
        self.assertEqual(result.quality.market.report.status, QualityStatus.FAIL)
        self.assertEqual(self.current.status, S.COLLECTING)
        self.gate.assert_called_once()
        self.save.assert_not_called()

    def test_source_substitution_blocked_by_quality(self):
        event = self.news.fetch_events(instruments=ASSETS, window=window())[0]
        with patch.object(self.news, "fetch_events", return_value=(event.model_copy(update={"source_id": KEY}),)):
            result = self.collect()
        self.assertEqual(result.quality.news.report.counts.other_policy_exclusions, 1)
        self.assertIsNone(result.context)
        self.save.assert_not_called()

    def test_historical_exclusions_and_selection(self):
        rows = self.macro.fetch_observations(indicators=self.request.indicators, window=window())
        future = rows[-1].model_copy(update={"available_at": datetime(2026, 1, 1, tzinfo=UTC)})
        old = rows[0].model_copy(update={"available_at": datetime(2024, 1, 1, tzinfo=UTC)})
        with patch.object(self.macro, "fetch_observations", return_value=(*rows, future, old)):
            result = self.collect()
        counts = result.quality.macro.report.counts
        self.assertEqual((counts.future_excluded, counts.before_window_excluded,
                          counts.superseded_revisions), (1, 1, 2))
        self.assertEqual(len(result.context.bundle.macro), 2)
        self.assertEqual(result.context.bundle.request.window, self.request.window)

    def test_conflict_starting_collection(self):
        self.start.side_effect = runs.ResearchConflict()
        with self.assertRaises(runs.ResearchConflict):
            self.collect()
        self.acquire.assert_not_called()

    def test_changed_scope_at_transition(self):
        self.start.side_effect = None
        self.start.return_value = run_row(S.COLLECTING).model_copy(update={"context_version": 3})
        with self.assertRaises(runs.ResearchConflict):
            self.collect()
        self.acquire.assert_not_called()

    def test_run_revised_during_acquisition(self):
        def revise(**kwargs):
            self.current = run_row(S.COLLECTING).model_copy(update={"context_version": 3})
            return ()
        with patch.object(self.news, "fetch_events", side_effect=revise):
            with self.assertRaises(runs.ResearchConflict):
                self.collect()
        self.read.assert_called_once()
        self.assertEqual(self.save.call_args.args[0].context_version, 2)

    def test_snapshot_failure_propagates(self):
        self.save.side_effect = snapshots.DatabaseUnavailable()
        with self.assertRaises(snapshots.DatabaseUnavailable):
            self.collect()
        self.assertEqual(self.current.status, S.COLLECTING)

    def test_recovery_never_reacquires(self):
        prepared = self.collect()
        snapshot = self.save.call_args.args[1]
        raw = serialize_snapshot(snapshot)
        stored = StoredResearchSnapshot(self.current, snapshot.schema_version, raw,
                                        snapshot_digest(raw), self.current.started_at)
        self.acquire.side_effect = AssertionError("unexpected acquisition")
        with patch.object(ProviderRegistry, "resolve", side_effect=AssertionError("provider access")), \
             patch.object(snapshots, "get_snapshot", return_value=stored):
            with self.assertRaises(InvalidTransition):
                self.collect()
            recovered = recover_research_data(KEY, expected_context_version=2)
        self.assertEqual(recovered, prepared)
        self.acquire.assert_called_once()
        self.save.assert_called_once()
        self.evaluate.assert_called_once()


class ConcurrentTests(unittest.TestCase):
    def test_two_collectors_one_snapshot(self):
        # Simulate the database's guarded UPDATE under a transaction lock.
        original = run_row(S.COLLECTING)
        barrier = Barrier(2, timeout=10)
        lock = Lock()
        inserted = []

        class Connection:
            def transaction(self):
                return lock

            def execute(self, sql, params):
                self.rowcount = 1
                inserted.append(params)
                return self

        def read(key):
            barrier.wait()
            return original.model_copy()

        def update(connection, sql, params):
            self.assertTrue(lock.locked())
            self.assertEqual(params, ("RESEARCHING", 0, KEY, "COLLECTING", 2))
            if not inserted:
                return run_row(S.RESEARCHING)
            return None

        def collect():
            registry, _ = connectors()
            try:
                return collect_and_prepare_research_data(
                    KEY, sample_request(), registry=registry, expected_context_version=2,
                )
            except runs.ResearchConflict:
                return None

        with patch.object(runs, "get", side_effect=read), \
             patch.object(snapshots, "get_connection", side_effect=lambda: nullcontext(Connection())), \
             patch.object(runs, "_on_connection", side_effect=update), ThreadPoolExecutor(2) as workers:
            results = list(workers.map(lambda _: collect(), range(2)))
        self.assertEqual(sum(result is not None for result in results), 1)
        self.assertEqual(len(inserted), 1)
