import asyncio
import json
from collections import Counter

import pytest

from tradex_ai.orchestration import ResearchOrchestrator
from tradex_ai.providers import registry
from tradex_ai.providers.config import ProviderError
from tradex_ai.providers.mock_provider import MockProvider
from tradex_ai.schemas import AgentTask, ResearchSynthesis

STAMP = "2026-01-01T00:00:00Z"
CLAIMS = {
    "HYPOTHESIS": "Hypothesis: compare short and long averages",
    "MARKET_REGIME": "Unsuitable market conditions",
    "SIGNAL_DISCOVERY": "Insufficient signal evidence",
    "RISK_RESEARCH": "Significant risk of loss",
    "EVENT_INTERPRETATION": "Support: synthetic event",
}


def seed(**context):
    obs = dict(instrument="TEST", observed_at=STAMP, name="test", value=1)
    return AgentTask(
        run_id="r", task_id="t", agent_role="STRATEGY_RESEARCHER", objective="Synthetic",
        context_snapshot_id="s", instrument_scope=["TEST"], timeframe="1d", time_cutoff=STAMP,
        allowed_tools=[], constraints=context, output_schema="AgentOutput", market_data=[obs],
        technical_indicators=[obs], portfolio_information={"positions": {}},
        news_and_events=[dict(source="fixture", headline="Test", published_at=STAMP)],
    )


@pytest.fixture
def calls(monkeypatch):
    monkeypatch.setattr(registry, "environment", lambda: {})
    seen = []
    original = MockProvider.request

    async def respond(self, task, messages):
        name = self.binding.agent.value
        seen.append((name, task))
        payload = json.loads(await original(self, task, messages))
        claim = CLAIMS.get(name, "Contradiction: lacks history")
        payload.update(
            status="SUCCESS", warnings=[], uncertainty=[], confidence=0.5,
            findings=[dict(claim=claim, confidence=0.5, evidence_refs=["s"])],
            summary="REVISE" if name == "STRATEGY_CRITIC" else "Test",
        )
        return json.dumps(payload)

    monkeypatch.setattr(MockProvider, "request", respond)
    return seen


def test_concurrent_start_and_critic_barrier(calls, monkeypatch):
    original = MockProvider.request
    started, finished = set(), set()
    gate = asyncio.Event()
    pipeline = ResearchOrchestrator(timeout=2, retries=0)

    async def barrier(self, task, messages):
        name = self.binding.agent.value
        if name == "STRATEGY_CRITIC":
            assert finished == set(CLAIMS)
            assert len(pipeline.outputs) == 5
        else:
            started.add(name)
            if len(started) == 5:
                gate.set()
            await gate.wait()
            finished.add(name)
        return await original(self, task, messages)

    monkeypatch.setattr(MockProvider, "request", barrier)
    result = asyncio.run(pipeline.run(seed()))
    assert started == finished == set(CLAIMS)
    assert len(calls) == len(pipeline.outputs) == 6
    assert calls[-1][0] == "STRATEGY_CRITIC"
    for name, task in calls:
        assert task.task_id == "t:" + name and task.run_id == "r"
        assert task.agent_role == registry.assignment(name).role
        assert task.instrument_scope == ["TEST"] and task.context_snapshot_id == "s"
        assert task.timeframe == "1d" and task.time_cutoff == seed().time_cutoff
    context = calls[-1][1].constraints
    assert len(context["research_findings"]) == 5
    assert len(context["contradictory_findings"]) == 3
    assert len(context["risk_observations"]) == len(context["supporting_findings"]) == 1
    assert context["candidate_hypotheses"][0]["hypothesis_id"] == "t:HYPOTHESIS:1"
    assert len(result.contradictory_findings) == 4
    assert all(any(f.claim in c for c in result.unresolved_conflicts)
               for f in result.contradictory_findings)
    assert ResearchSynthesis.model_validate_json(result.model_dump_json()) == result


@pytest.mark.parametrize("message,count", [
    ("Rate limited", 2), ("Provider unavailable", 2), ("Request timeout", 2),
    ("Authentication failed", 1), ("Invalid model ID or request", 1), ("Malformed JSON", 1),
])
def test_retry_policy(calls, monkeypatch, message, count):
    attempts = Counter()
    original = MockProvider.request

    async def fail(self, task, messages):
        attempts[task.task_id] += 1
        if self.binding.agent == "MARKET_REGIME":
            raise ProviderError(message)
        return await original(self, task, messages)

    monkeypatch.setattr(MockProvider, "request", fail)
    pipeline = ResearchOrchestrator(retries=1)
    result = asyncio.run(pipeline.run(seed()))
    assert attempts["t:MARKET_REGIME"] == count
    assert len(attempts) == 6 and sum(attempts.values()) == 5 + count
    assert "Incomplete" in result.synthesis_summary
    assert result.ranked_hypotheses and result.supporting_findings
    assert len(calls[-1][1].constraints["research_outputs"]) == 4
    assert any("MARKET_REGIME" in w for w in result.warnings)


def test_timeout_partial_and_exception(calls, monkeypatch):
    pipeline = ResearchOrchestrator(timeouts={"RISK_RESEARCH": 0.05}, retries=0)

    async def hang(task):
        await asyncio.Event().wait()

    async def broken(task):
        raise RuntimeError("private detail")

    monkeypatch.setattr(pipeline.researchers[3], "run", hang)
    monkeypatch.setattr(pipeline.researchers[1], "run", broken)
    task = seed()
    task.news_and_events = None
    result = asyncio.run(pipeline.run(task))
    assert pipeline.outputs["t:RISK_RESEARCH"].status == "TIMEOUT"
    assert pipeline.outputs["t:MARKET_REGIME"].status == "FAILED"
    assert pipeline.outputs["t:EVENT_INTERPRETATION"].status == "PARTIAL"
    assert result.supporting_findings and "private detail" not in result.model_dump_json()
    notes = calls[-1][1].constraints["research_limitations"]
    for status in ["TIMEOUT", "FAILED", "PARTIAL"]:
        assert any(status in w for w in notes)


def test_no_candidates(calls, monkeypatch):
    monkeypatch.setitem(CLAIMS, "HYPOTHESIS", "Observation only")
    result = asyncio.run(ResearchOrchestrator().run(seed()))
    assert len(calls) == 5 and not result.ranked_hypotheses
    assert any("skipped" in w for w in result.warnings)


def test_rejection(calls, monkeypatch):
    original = MockProvider.request

    async def reject(self, task, messages):
        response = json.loads(await original(self, task, messages))
        if self.binding.agent == "STRATEGY_CRITIC":
            response["summary"] = "REJECT"
        return json.dumps(response)

    monkeypatch.setattr(MockProvider, "request", reject)
    result = asyncio.run(ResearchOrchestrator().run(seed()))
    assert not result.ranked_hypotheses
    assert result.rejected_candidates[0].hypothesis_id == "t:HYPOTHESIS:1"
    assert "lacks history" in result.rejected_candidates[0].reason


def test_dedup_ranking_and_missing_evidence(calls):
    candidate = dict(
        hypothesis_id="a", title="Same title", description="Demo", instrument_scope=["TEST"],
        timeframe="1d", proposed_logic="Compare short AND long averages.",
        assumptions=["A"], evidence_refs=["ref"], confidence=0.8,
    )
    task = seed(candidate_hypotheses=[
        candidate, dict(candidate, hypothesis_id="b", assumptions=["B"], evidence_refs=["extra"]),
        dict(candidate, hypothesis_id="c", proposed_logic="Different logic", evidence_refs=[],
             confidence=1),
    ])
    pipeline = ResearchOrchestrator()
    result = asyncio.run(pipeline.run(task))
    assert result == asyncio.run(pipeline.run(task))
    first, second = result.ranked_hypotheses
    assert first.hypothesis_id == "a" and first.assumptions == ["A", "B"]
    assert first.evidence_refs == ["ref", "extra", "s"]
    assert second.hypothesis_id == "c" and not second.evidence_refs
    assert any("no supplied evidence" in w for w in result.warnings)
    assert all(0 <= row.score <= 100 for row in result.scoring_breakdown)
    totals = [row.score for row in result.scoring_breakdown if row.criterion == "total"]
    assert totals[0] > totals[1] == 0
    weighted = ResearchOrchestrator(weights={"support": 100, "references": 100})
    assert any(row.score == 100 and row.criterion == "total"
               for row in asyncio.run(weighted.run(task)).scoring_breakdown)


@pytest.mark.parametrize("options", [
    {"timeout": 0}, {"retries": -1}, {"retries": 6}, {"weights": {"confidence": -1}},
])
def test_invalid_settings(options):
    with pytest.raises(ValueError):
        ResearchOrchestrator(**options)
