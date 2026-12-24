"""Offline execution through real snapshot deserialization and mocked database boundaries."""
from dataclasses import replace
from decimal import Decimal
import unittest
from unittest.mock import Mock, patch
from uuid import UUID

from pydantic import ValidationError

from app.agents.base import AgentBatchNotReadyError, AgentExecutionError, AgentRegistryError
from app.agents.registry import AgentRegistry
from app.data import acquisition, quality_service
from app.data.providers.sample import build_sample_registry
from app.data.registry import Category, ProviderRegistry
from app.repositories import research_repository as runs, research_snapshot_repository as snapshots
from app.schemas.agents import (
    EXECUTION_ORDER, AgentExecutionStatus as Status, AgentType, FailureCode, FindingDraft,
)
from app.schemas.research import ResearchRun
from app.schemas.research_data import ResearchDataContext
from app.schemas.research_snapshot import (
    ResearchSnapshotInvalid, ResearchSnapshotNotFound, StoredResearchSnapshot,
    build_research_snapshot, serialize_snapshot, snapshot_digest,
)
from app.services import research_data_service as recovery, research_service
from app.services.research_agent_service import execute_research_agents
from app.workflows.state_machine import InvalidTransition, RunStatus
from tests.test_acquisition import sample_request
from tests.test_agent_registry import agents
from tests.test_research_snapshot import sample


def propose(request):
    return (FindingDraft(claim="Synthetic observation", evidence_refs=(request.catalogue[0],),
                         confidence=Decimal("0.800"),
                         related_finding_ids=tuple(f.finding_id for f in request.upstream_findings)),)


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("psycopg.connect", side_effect=AssertionError("Database access")))
        self.registry, self.members = agents()
        self.lookup = self.enterContext(patch.object(snapshots, "get_snapshot"))
        self.current = self.enterContext(patch.object(runs, "get"))
        self.save = self.enterContext(patch.object(snapshots, "save_and_transition",
                                                   side_effect=AssertionError("Write")))
        self.transition = self.enterContext(patch.object(runs, "transition",
                                                         side_effect=AssertionError("Transition")))
        self.install(sample())

    def install(self, snapshot):
        c = snapshot.context
        self.key = c.run_id
        request = c.bundle.request
        self.run = ResearchRun(run_id=c.run_id, context_version=c.context_version, objective=c.objective,
                               universe=list(request.instruments), timeframe=request.timeframe,
                               started_at=request.window.as_of, status=RunStatus.RESEARCHING)
        raw = serialize_snapshot(snapshot)
        self.lookup.return_value = StoredResearchSnapshot(
            self.run, snapshot.schema_version, raw, snapshot_digest(raw), self.run.started_at)
        self.current.return_value = self.run

    def execute(self, version=1):
        return execute_research_agents(self.key, expected_context_version=version, registry=self.registry)

    def assert_idle(self):
        self.assertFalse(any(a.calls for a in self.members))
        self.save.assert_not_called()
        self.transition.assert_not_called()

    def test_six_successful_empty(self):
        batch = self.execute()
        self.assertTrue(batch.execution_complete)
        self.assertEqual(batch.usable_findings, ())
        self.assertEqual(len(batch.results), 6)
        self.assertTrue(all(r.status == Status.SUCCESS for r in batch.results))

    def test_exact_recovery_and_final_check(self):
        with patch.object(recovery, "recover_research_data", wraps=recovery.recover_research_data) as read:
            self.execute()
        read.assert_called_once_with(self.key, expected_context_version=1)
        self.lookup.assert_called_once_with(self.key, 1)
        self.current.assert_called_once_with(self.key)
        self.save.assert_not_called()
        self.transition.assert_not_called()

    def test_no_provider_or_quality_reexecution(self):
        for module, name in ((ProviderRegistry, "resolve"), (acquisition, "acquire_research_data"),
                             (quality_service, "evaluate_data_quality"), (recovery, "prepare_research_data")):
            self.enterContext(patch.object(module, name, side_effect=AssertionError(name)))
        self.assertTrue(self.execute().execution_complete)

    def test_real_sample_pipeline_to_recovery(self):
        request = sample_request()
        rows = acquisition.acquire_research_data(build_sample_registry(), request)
        quality = quality_service.evaluate_data_quality(
            request, market_records=rows.market_records, news_records=rows.news_records,
            macro_records=rows.macro_records, portfolio_records=rows.portfolio_records)
        context = ResearchDataContext(run_id=self.key, context_version=1, objective="Synthetic",
                                      bundle=quality_service.require_research_ready(quality))
        self.install(build_research_snapshot(context, quality))
        self.members[0].action = lambda req: (FindingDraft(claim="All", evidence_refs=req.catalogue),)
        finding, = self.execute().usable_findings
        self.assertEqual({ref.category for ref in finding.evidence_refs}, set(Category))
        for ref in finding.evidence_refs:
            self.assertEqual(ref.source_id, getattr(request, ref.category.value.lower() + "_source_id"))
            self.assertEqual(ref.window, request.window)
        self.assertEqual(len([r for r in finding.evidence_refs if r.category == Category.MACRO]), 2)

    def test_order_shared_input_and_critic(self):
        order = []

        def record(request):
            order.append(request.agent_type)
            return propose(request)

        for agent in self.members:
            agent.action = record
        with patch.object(self.registry, "resolve", wraps=self.registry.resolve) as resolve:
            batch = self.execute()
        self.assertEqual(order, list(EXECUTION_ORDER))
        self.assertEqual(resolve.call_count, 6)
        base = self.members[0].calls[0]
        for agent in self.members:
            request, = agent.calls
            self.assertIs(request.context, base.context)
            self.assertIs(request.catalogue, base.catalogue)
            if agent is not self.members[-1]:
                self.assertEqual(request.upstream_findings, ())
        self.assertEqual(request.upstream_findings, batch.usable_findings[:-1])
        self.assertEqual(set(batch.usable_findings[-1].related_finding_ids),
                         {f.finding_id for f in request.upstream_findings})

    def test_no_diagnostics_or_excluded_data(self):
        self.execute()
        request = self.members[0].calls[0]
        self.assertEqual(request.context.news, ())
        self.assertEqual(len(request.catalogue), 4)
        self.assertEqual(len(request.context.macro), 1)
        self.assertFalse(hasattr(request.context, "quality_report"))
        self.assertTrue(all(r.available_at <= request.context.window.as_of for r in request.catalogue))

    def test_deterministic_retry(self):
        for agent in self.members:
            agent.action = propose
        one = self.execute()
        two = self.execute()
        self.assertEqual(one.model_dump_json(), two.model_dump_json())
        self.assertEqual(len({f.finding_id for f in one.usable_findings}), 6)
        self.assertEqual(self.lookup.call_count, 2)

    def test_immutable_batch(self):
        with self.assertRaises(ValidationError):
            self.execute().results = ()

    def test_registry_incomplete_no_execution(self):
        self.registry = AgentRegistry()
        for agent in self.members[:-1]:
            self.registry.register(agent)
        with self.assertRaises(AgentRegistryError):
            self.execute()
        self.assert_idle()

    def test_invalid_last_agent_no_execution(self):
        self.members[-1].version = "changed"
        with self.assertRaises(AgentRegistryError):
            self.execute()
        self.assert_idle()

    def test_metadata_changes_during_execution(self):
        def change(request):
            self.members[0].agent_type = AgentType.RISK_RESEARCH
            return ()

        self.members[0].action = change
        with self.assertRaises(AgentRegistryError):
            self.execute()
        self.assertFalse(self.members[1].calls)

    def test_later_agent_changes_earlier_version(self):
        def change(request):
            self.members[0].version = "changed"
            return ()

        self.members[-1].action = change
        with self.assertRaises(AgentRegistryError):
            self.execute()

    def test_independent_failures_and_skipped_critic(self):
        self.members[0].action = propose
        self.members[1].action = Mock(side_effect=AgentExecutionError("private-marker"))
        self.members[2].action = Mock(side_effect=OSError("private-marker"))
        batch = self.execute()
        self.assertFalse(batch.execution_complete)
        self.assertIsNone(batch.usable_findings)
        self.assertEqual(len(batch.results[0].findings), 1)
        self.assertEqual(batch.failed_agents, EXECUTION_ORDER[1:3])
        self.assertEqual(batch.skipped_agents, (AgentType.STRATEGY_CRITIC,))
        self.assertEqual(batch.results[-1].failure_code, FailureCode.UPSTREAM_FAILED)
        self.assertNotIn("private-marker", batch.model_dump_json())
        self.assertEqual([len(a.calls) for a in self.members], [1, 1, 1, 1, 1, 0])

    def test_critic_failure_blocks_aggregate(self):
        self.members[0].action = propose
        self.members[-1].action = Mock(side_effect=RuntimeError("private-marker"))
        batch = self.execute()
        self.assertEqual(batch.failed_agents, (AgentType.STRATEGY_CRITIC,))
        self.assertEqual(batch.skipped_agents, ())
        self.assertIsNone(batch.usable_findings)

    def test_explicit_retry(self):
        self.members[0].action = Mock(side_effect=LookupError("private-marker"))
        self.assertIsNone(self.execute().usable_findings)
        self.members[0].action = propose
        self.assertEqual(len(self.execute().usable_findings), 1)
        self.assertEqual(len(self.members[-1].calls), 1)

    def test_programming_error_propagates(self):
        for error in (AssertionError, TypeError):
            self.members[0].action = Mock(side_effect=error("bug"))
            with self.assertRaises(error):
                self.execute()

    def test_malformed_outputs(self):
        for value in (None, {}, [], "bad", (None,), (object(),) * 101):
            self.members[0].action = Mock(return_value=value)
            batch = self.execute()
            self.assertEqual(batch.results[0].failure_code, FailureCode.INVALID_OUTPUT)
            self.assertIsNone(batch.usable_findings)

    def test_invalid_confidence_during_execution(self):
        self.members[0].action = lambda r: (FindingDraft(claim="bad", evidence_refs=r.catalogue,
                                                         confidence=0.1),)
        self.assertEqual(self.execute().results[0].failure_code, FailureCode.INVALID_OUTPUT)

    def test_corrupt_nested_model_is_invalid_output(self):
        def corrupt(request):
            ref = request.catalogue[0].model_copy(update={"source_reference": []})
            return (propose(request)[0].model_copy(update={"evidence_refs": (ref,)}),)

        self.members[0].action = corrupt
        batch = self.execute()
        self.assertEqual(batch.results[0].failure_code, FailureCode.INVALID_OUTPUT)
        self.assertIsNone(batch.usable_findings)

    def test_duplicate_output_rejects_whole_result(self):
        self.members[1].action = lambda r: propose(r) * 2
        result = self.execute().results[1]
        self.assertEqual(result.findings, ())
        self.assertEqual(result.status, Status.FAILED)

    def test_cross_attempt_evidence_rejected(self):
        self.execute()
        old = self.members[0].calls[0].catalogue
        self.members[0].action = lambda r: (FindingDraft(claim="Replay", evidence_refs=old),)
        self.assertIsNone(self.execute().usable_findings)

    def test_unknown_critic_reference(self):
        self.members[-1].action = lambda r: (FindingDraft(
            claim="Fake", evidence_refs=r.catalogue, related_finding_ids=(UUID(int=9),)),)
        self.assertEqual(self.execute().results[-1].failure_code, FailureCode.INVALID_OUTPUT)

    def test_invalid_version_before_recovery(self):
        for version in (True, 0, -1, "1"):
            with self.assertRaises(ValueError):
                self.execute(version)
        self.lookup.assert_not_called()

    def test_recovery_failure_prevents_execution(self):
        for error in (ResearchSnapshotNotFound, research_service.RunNotFound, runs.ResearchConflict,
                      InvalidTransition):
            self.lookup.side_effect = error()
            with self.assertRaises(error):
                self.execute()
        self.assert_idle()

    def test_corrupted_snapshot(self):
        self.lookup.return_value = replace(self.lookup.return_value, payload=b"invalid")
        with self.assertRaises(ResearchSnapshotInvalid):
            self.execute()
        self.assert_idle()

    def test_absent_or_mismatched_context(self):
        recovered = recovery.recover_research_data(self.key, expected_context_version=1)
        for changed in (replace(recovered, context=None), replace(recovered, context_version=2),
                        replace(recovered, run_id=UUID(int=9)),
                        replace(recovered, context=recovered.context.model_copy(update={"context_version": 2}))):
            with patch.object(recovery, "recover_research_data", return_value=changed):
                with self.assertRaises(AgentBatchNotReadyError):
                    self.execute()
        self.assert_idle()

    def test_failed_quality_blocks_execution(self):
        recovered = recovery.recover_research_data(self.key, expected_context_version=1)
        failed = quality_service.evaluate_data_quality(
            recovered.quality.request, market_records=(), news_records=(),
            macro_records=(), portfolio_records=())
        self.assertFalse(failed.research_ready)
        with patch.object(recovery, "recover_research_data", return_value=replace(recovered, quality=failed)):
            with self.assertRaises(AgentBatchNotReadyError):
                self.execute()
        self.assert_idle()

    def test_stale_final_run(self):
        for field, value in dict(run_id=UUID(int=9), status=RunStatus.STOPPED, context_version=2,
                                 timeframe="other", universe=["OTHER"], objective="other").items():
            self.current.return_value = self.run.model_copy(update={field: value})
            with self.subTest(field=field), self.assertRaises(runs.ResearchConflict):
                self.execute()
        self.save.assert_not_called()
        self.transition.assert_not_called()
