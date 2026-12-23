import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from tradex_ai.api import app as api
from tradex_ai.providers import registry
from tradex_ai.providers.base import ChatProvider
from tradex_ai.providers.config import ProviderError
from tradex_ai.providers.mock_provider import MockProvider
from tradex_ai.schemas import AgentTask, ResearchSynthesis, StrategyProposal


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(registry, "environment", lambda: {})
    monkeypatch.setattr(api, "environment", lambda: {"GROQ_STRATEGY_CRITIC_API_KEY": "private-test"})

    async def forbid(*args):
        pytest.fail("Unexpected network request")

    monkeypatch.setattr(ChatProvider, "request", forbid)
    with TestClient(api.create_app()) as c:
        yield c


@pytest.mark.parametrize("decision,status,http", [
    ("APPROVE", "READY", 200), ("REVISE", "DRAFT", 200), ("REJECT", "REJECTED", 409),
    ("timeout", "NEEDS_INPUT", 422), ("auth", "NEEDS_INPUT", 422),
    ("wrong_task", "NEEDS_INPUT", 422), ("empty", "NEEDS_INPUT", 422),
])
def test_exact_final_review(client, monkeypatch, decision, status, http):
    # Scripted test fixtures only. The default mock always requests revision.
    original = MockProvider.request
    calls = []
    gate = asyncio.Event()
    completed = set()

    async def scripted(self, task, messages):
        calls.append(AgentTask.model_validate_json(messages[1]["content"]))
        name = self.binding.agent.value
        claim = "Support: synthetic sample"
        summary = "Synthetic observation"
        if name != "STRATEGY_CRITIC":
            if len(calls) == 5:
                gate.set()
            await asyncio.wait_for(gate.wait(), 2)
            completed.add(name)
            if name == "RISK_RESEARCH":
                claim = "Contradiction: insufficient history"
        else:
            assert len(completed) == 5
            summary = "APPROVE"
            if "final_proposal" in task.constraints:
                if decision == "timeout":
                    raise TimeoutError("private-test")
                if decision == "auth":
                    raise ProviderError("Authentication failed")
                if decision == "empty":
                    return ""
                if decision in ("REJECT", "REVISE"):
                    summary = decision
        result = json.loads(await original(self, task, messages))
        if decision == "wrong_task" and "final_proposal" in task.constraints:
            result["task_id"] = "research:STRATEGY_CRITIC"
        return json.dumps(dict(result, status="SUCCESS", summary=summary, warnings=[],
                               findings=[dict(claim=claim, confidence=0.6, evidence_refs=["sample"])]))

    monkeypatch.setattr(MockProvider, "request", scripted)
    stamp = api.SAMPLE["time_cutoff"]
    obs = dict(instrument="DEMO", name="sample", value=1, observed_at=stamp)
    seed = dict(api.SAMPLE, run_id="test", market_data=[obs], technical_indicators=[obs],
                portfolio_information={"positions": {}},
                news_and_events=[dict(headline="Synthetic", published_at=stamp, source="demo")])
    response = client.post(api.ROOT, json=seed)
    assert response.status_code == 201
    run = response.json()
    assert len(run["agent_outputs"]) == len(calls) == 6 and run["status"] == "COMPLETE"
    assert run["critic"]["summary"] == "APPROVE"
    synthesis = ResearchSynthesis.model_validate(run["synthesis"])
    assert synthesis.contradictory_findings and synthesis.supporting_findings
    assert synthesis.evidence_refs == ["sample"]
    assert synthesis.ranked_hypotheses[0].hypothesis_id == "demo"
    details = dict(api.DETAILS, parameters={"period": 9},
                   position_sizing_assumptions=["Synthetic only"],
                   stop_conditions=[dict(api.DETAILS["exit_conditions"], value=62)])
    path = api.ROOT + "/test"
    res = client.post(path + "/proposals", json=details)
    assert res.status_code == http and "private-test" not in response.text + res.text
    data = res.json()
    assert data["status"] == status and data["eligible_for_backtesting"] == (status == "READY")
    assert len(calls) == len({c.task_id for c in calls}) == 7
    assert {c.run_id for c in calls} == {"test"}
    assert {c.task_id for c in calls[:6]} == set(run["agent_outputs"])
    assert calls[5].agent_role == calls[6].agent_role == "RISK_CRITIC"
    context = calls[6].constraints
    assert context["contradictory_findings"] and context["supporting_findings"]
    reviewed = context["final_proposal"]
    for key in details.keys() - {"hypothesis_id"}:
        assert reviewed[key] == details[key]
    if data["proposal"]:
        proposal = StrategyProposal.model_validate(data["proposal"])
        assert proposal.critic_verdict == decision
        assert proposal.model_dump(mode="json", exclude={"critic_verdict"}) == reviewed
    else:
        assert not data["eligible_for_backtesting"]
    assert client.get(path).json() == run


def test_no_research_context(client):
    response = client.post(api.ROOT, json=dict(api.SAMPLE, constraints={}))
    assert response.status_code == 201
    assert response.json()["status"] == "PARTIAL"
    assert response.json()["critic"] is None and response.json()["warnings"]


def test_invalid_request_and_injected_review(client):
    for body in ({}, dict(api.SAMPLE, constraints={"final_proposal": {}})):
        assert client.post(api.ROOT, json=body).status_code == 422


def test_exception_log_protection(client, monkeypatch, caplog):
    async def fail(*args):
        raise RuntimeError("private-test")

    monkeypatch.setattr(api.ResearchOrchestrator, "run", fail)
    response = client.post(api.ROOT, json=api.SAMPLE)
    assert response.status_code == 500
    assert "private-test" not in caplog.text + response.text
