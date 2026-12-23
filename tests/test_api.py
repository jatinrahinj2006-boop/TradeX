from importlib import import_module

import pytest
from fastapi.testclient import TestClient

from tradex_ai.providers import registry
from tradex_ai.providers.base import ChatProvider
from tradex_ai.schemas import AgentStatus, ResearchSynthesis, StrategyProposal


@pytest.fixture
def api(monkeypatch):
    monkeypatch.delenv("TRADEX_LIVE_INFERENCE", raising=False)
    monkeypatch.setattr(registry, "environment", lambda: {})

    async def block(*args, **kwargs):
        pytest.fail("Unexpected live provider request")

    monkeypatch.setattr(ChatProvider, "request", block)
    module = import_module("tradex_ai.api.app")
    monkeypatch.setattr(module, "environment", lambda: {"GROQ_RISK_RESEARCH_API_KEY": "private-fixture"})
    return module


@pytest.fixture
def client(api):
    with TestClient(api.create_app(), raise_server_exceptions=False) as c:
        yield c


def test_health_docs(client, api):
    assert client.get("/health").json()["status"] == "ok"
    for path in ("/docs", "/redoc", "/openapi.json"):
        response = client.get(path)
        assert response.status_code == 200 and "private-fixture" not in response.text


def test_mock_run(client, api):
    res = client.post(api.ROOT, json=api.SAMPLE)
    assert res.status_code == 201
    data = res.json()
    assert len(data["agent_outputs"]) == 6 and data["status"] == "PARTIAL"
    assert data["critic"]["summary"] == "REVISE"
    ResearchSynthesis.model_validate(data["synthesis"])
    path = api.ROOT + "/" + data["run_id"]
    assert client.get(path).json() == data
    draft = client.post(path + "/proposals", json=api.DETAILS)
    assert draft.status_code == 200 and not draft.json()["eligible_for_backtesting"]
    assert StrategyProposal.model_validate(draft.json()["proposal"]).critic_verdict == "REVISE"


def test_duplicate_and_unknown(client, api):
    path = api.ROOT + "/demo"
    assert client.get(path).status_code == 404
    assert client.post(path + "/proposals", json=api.DETAILS).status_code == 404
    body = dict(api.SAMPLE, run_id="demo")
    assert client.post(api.ROOT, json=body).status_code == 201
    assert client.post(api.ROOT, json=body).status_code == 409
    assert client.post(path + "/proposals", json={"hypothesis_id": "other"}).status_code == 404
    res = client.post(path + "/proposals", json={"hypothesis_id": "demo"})
    assert res.status_code == 422 and res.json()["status"] == "NEEDS_INPUT"


def test_rejected(client, api, monkeypatch):
    from tradex_ai.agents import StrategyCriticAgent
    original = StrategyCriticAgent.run

    async def reject(self, task):
        result = await original(self, task)
        result.status = AgentStatus.SUCCESS
        result.summary = "REJECT"
        return result

    monkeypatch.setattr(StrategyCriticAgent, "run", reject)
    client.post(api.ROOT, json=dict(api.SAMPLE, run_id="reject"))
    res = client.post(api.ROOT + "/reject/proposals", json=api.DETAILS)
    assert res.status_code == 409 and res.json()["status"] == "REJECTED"
    assert not res.json()["eligible_for_backtesting"]


@pytest.mark.parametrize("body", [
    {"unexpected": "private-fixture"}, {"objective": "private-fixture"},
    {"constraints": {"candidate_hypotheses": [{}]}},
    {"constraints": {"strategy_details": {"demo": {"exit_conditions": "eval()"}}}},
    {"run_id": "bad/path"},
])
def test_sanitized_validation(client, api, body):
    res = client.post(api.ROOT, json=api.SAMPLE | body)
    assert res.status_code == 422 and "private-fixture" not in res.text


def test_safe_exception_and_reservation_release(client, api, monkeypatch):
    async def broken(*args):
        raise RuntimeError("private-fixture")

    body = dict(api.SAMPLE, run_id="repeat")
    with monkeypatch.context() as patch:
        patch.setattr(api.ResearchOrchestrator, "run", broken)
        res = client.post(api.ROOT, json=body)
    assert res.status_code == 500 and "private-fixture" not in res.text
    assert client.post(api.ROOT, json=body).status_code == 201


def test_import_without_inference(monkeypatch):
    import importlib

    def blocked(*args, **kwargs):
        pytest.fail("Startup attempted provider resolution")

    monkeypatch.setattr(registry, "resolve", blocked)
    monkeypatch.setenv("TRADEX_LIVE_INFERENCE", "0")
    module = importlib.reload(import_module("tradex_ai.api.app"))
    with TestClient(module.app) as c:
        assert c.get("/health").status_code == 200


def test_sensitive_model_output_blocked(client, api, monkeypatch):
    original = api.ResearchOrchestrator.run

    async def sensitive(self, task):
        result = await original(self, task)
        result.warnings.append("private-fixture")
        return result

    monkeypatch.setattr(api.ResearchOrchestrator, "run", sensitive)
    response = client.post(api.ROOT, json=api.SAMPLE)
    assert response.status_code == 422 and "private-fixture" not in response.text
