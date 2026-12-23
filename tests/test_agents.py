import asyncio
import json
from pathlib import Path

import pytest

from tradex_ai import agents
from tradex_ai.providers import registry
from tradex_ai.providers.base import ChatProvider
from tradex_ai.providers.config import ProviderError
from tradex_ai.providers.mock_provider import MockProvider
from tradex_ai.schemas import AgentOutput, AgentTask

CASES = [
    (agents.HypothesisAgent, "HYPOTHESIS", "STRATEGY_RESEARCHER", "NVIDIA"),
    (agents.MarketRegimeAgent, "MARKET_REGIME", "MARKET_ANALYST", "NVIDIA"),
    (agents.SignalDiscoveryAgent, "SIGNAL_DISCOVERY", "TECHNICAL_ANALYST", "NVIDIA"),
    (agents.RiskResearchAgent, "RISK_RESEARCH", "MACRO_ANALYST", "GROQ"),
    (agents.EventInterpretationAgent, "EVENT_INTERPRETATION", "NEWS_ANALYST", "GROQ"),
    (agents.StrategyCriticAgent, "STRATEGY_CRITIC", "RISK_CRITIC", "GROQ"),
]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    env = {}
    monkeypatch.setattr(registry, "environment", lambda: env)

    async def block(*args):
        pytest.fail("Live requests are forbidden")

    monkeypatch.setattr(ChatProvider, "request", block)
    return env


def task(role="STRATEGY_RESEARCHER", **context):
    return AgentTask(
        run_id="r", task_id="t", agent_role=role, objective="Test",
        context_snapshot_id="snapshot", instrument_scope=["DEMO"], timeframe="1d",
        time_cutoff="2026-01-01T00:00:00Z", allowed_tools=[], output_schema="AgentOutput",
        constraints=context,
    )


@pytest.mark.parametrize("cls,name,role,service", CASES)
def test_independent_agent(cls, name, role, service, offline, monkeypatch):
    obj = cls(mock=True)
    assert isinstance(obj, agents.BaseAgent)
    original = MockProvider.request
    calls = []

    async def inspect(self, request, messages):
        calls.append(self.binding.agent)
        path = Path(agents.__file__).parent.parent / "prompts" / f"{name.lower()}_agent.txt"
        assert messages[0]["content"].startswith(path.read_text(encoding="utf8").strip())
        assert json.loads(messages[1]["content"])["agent_role"] == role
        return await original(self, request, messages)

    monkeypatch.setattr(MockProvider, "request", inspect)
    output = asyncio.run(obj.run(task(role)))
    assert calls == [name]
    assert isinstance(output, AgentOutput)
    assert (output.run_id, output.task_id, output.agent_role) == ("r", "t", role)
    assert output.status == "PARTIAL" and output.elapsed_ms >= 0
    assert any(w.startswith("Missing") for w in output.warnings)
    other = "NEWS_ANALYST" if role != "NEWS_ANALYST" else "RISK_CRITIC"
    with pytest.raises(ValueError, match="role"):
        asyncio.run(obj.run(task(other)))

    prefix = f"{service}_{name}"
    offline[prefix + "_API_KEY"] = "fixture-" + name
    offline[prefix + "_MODEL"] = "model-" + name
    seen = []

    async def fake(self, request, messages):
        seen.append(self.binding.provider)
        assert self.binding.key_var == prefix + "_API_KEY"
        assert self.binding.model_var == prefix + "_MODEL"
        assert self._settings.key.get_secret_value() == "fixture-" + name
        return await original(self, request, messages)

    monkeypatch.setattr(ChatProvider, "request", fake)
    result = asyncio.run(cls(mock=False).run(task(role)))
    assert seen == [service] and result.model_version == "model-" + name
    assert result.status == "PARTIAL"


@pytest.mark.parametrize("payload", [
    "", "{", "{}", ProviderError("Authentication failed"), ProviderError("Rate limited"),
    ProviderError("Provider unavailable"), ProviderError("private-text"), TimeoutError(),
    ProviderError("Request timeout"), RuntimeError("private-text"),
])
def test_safe_failure(monkeypatch, payload):
    async def respond(*args):
        if isinstance(payload, Exception):
            raise payload
        return payload

    monkeypatch.setattr(MockProvider, "request", respond)
    result = asyncio.run(agents.HypothesisAgent().run(task()))
    timeout = isinstance(payload, TimeoutError) or str(payload) == "Request timeout"
    assert result.status == ("TIMEOUT" if timeout else "FAILED")
    assert result.findings == result.evidence_refs == []
    assert "private-text" not in result.model_dump_json()


def respond_with(monkeypatch, **updates):
    original = MockProvider.request

    async def respond(*args):
        return json.dumps(json.loads(await original(*args)) | updates)

    monkeypatch.setattr(MockProvider, "request", respond)


@pytest.mark.parametrize("change", [
    {"confidence": -0.1}, {"confidence": 1.1}, {"run_id": "other"},
    {"evidence_refs": ["invented"]}, {"status": "PENDING"},
    {"findings": [dict(claim="x", confidence=1, evidence_refs=["invented"])]},
])
def test_invalid_response(monkeypatch, change):
    respond_with(monkeypatch, **change)
    assert asyncio.run(agents.HypothesisAgent().run(task())).status == "FAILED"


def test_valid_result(monkeypatch):
    request = task()
    request.market_data = AgentTask.model_validate({
        **request.model_dump(), "market_data": [dict(
            instrument="DEMO", name="close", value=3, observed_at=request.time_cutoff,
        )],
    }).market_data
    respond_with(monkeypatch, status="SUCCESS", confidence=1, evidence_refs=["snapshot"])
    assert asyncio.run(agents.HypothesisAgent().run(request)).status == "SUCCESS"


def test_critic(monkeypatch):
    critic = agents.StrategyCriticAgent()
    finding = dict(claim="Limited history", evidence_refs=["ref"], confidence=0.5)
    candidate = dict(
        hypothesis_id="h", instrument_scope=["DEMO"], timeframe="1d", title="Test",
        description="Candidate", proposed_logic="Compare observations",
        assumptions=[], evidence_refs=["ref"], confidence=0.2,
    )
    respond_with(monkeypatch, summary="APPROVE", status="SUCCESS", findings=[finding])
    assert asyncio.run(critic.run(task(critic.role, evidence_refs=["ref"]))).status == "FAILED"
    request = task(critic.role, candidate_hypotheses=[candidate], research_findings=[finding])
    assert asyncio.run(critic.run(request)).summary == "APPROVE"
    request.constraints["candidate_hypotheses"] = [{}]
    assert asyncio.run(critic.run(request)).status == "FAILED"
