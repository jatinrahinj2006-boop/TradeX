import asyncio
import json

import httpx
import httpx2
import pytest

from tradex_ai.providers import registry
from tradex_ai.providers.base import load_prompt, parse_output
from tradex_ai.providers.config import Agent, ProviderError
from tradex_ai.schemas import AgentTask

CASES = [
    ("HYPOTHESIS", "STRATEGY_RESEARCHER", "NVIDIA"),
    ("MARKET_REGIME", "MARKET_ANALYST", "NVIDIA"),
    ("SIGNAL_DISCOVERY", "TECHNICAL_ANALYST", "NVIDIA"),
    ("RISK_RESEARCH", "MACRO_ANALYST", "GROQ"),
    ("EVENT_INTERPRETATION", "NEWS_ANALYST", "GROQ"),
    ("STRATEGY_CRITIC", "RISK_CRITIC", "GROQ"),
]


def task(role):
    return AgentTask(
        run_id="run", task_id="task", agent_role=role, objective="Contract test",
        context_snapshot_id="snapshot", instrument_scope=["DEMO"], timeframe="1d",
        time_cutoff="2026-01-01T00:00:00Z", allowed_tools=[], constraints={},
        output_schema="AgentOutput",
    )


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    env = {}
    monkeypatch.setattr(registry, "environment", lambda: env)

    async def blocked(*args, **kwargs):
        pytest.fail("Network disabled")

    for module in (httpx, httpx2):
        monkeypatch.setattr(module.AsyncHTTPTransport, "handle_async_request", blocked)
    return env


def intercept(monkeypatch, provider, handler):
    module = httpx if provider == "GROQ" else httpx2

    async def send(self, request):
        status, payload = handler(request)
        return module.Response(status, json=payload, request=request)

    monkeypatch.setattr(module.AsyncHTTPTransport, "handle_async_request", send)


@pytest.mark.parametrize("name,role,provider", CASES)
def test_dedicated_sdk_request(name, role, provider, isolated, monkeypatch):
    for agent, _, service in CASES:
        if agent == name:
            service = provider
        isolated[f"{service}_{agent}_API_KEY"] = "fixture-" + agent
        isolated[f"{service}_{agent}_MODEL"] = "test-" + agent
    binding = registry.assignment(name)
    assert registry.assignment(role) == binding
    client = registry.resolve(role)
    assert client.binding.provider == provider
    assert client.binding.key_var == f"{provider}_{name}_API_KEY"
    assert client.binding.model_var == f"{provider}_{name}_MODEL"
    from tradex_ai.providers.groq_provider import GroqProvider
    from tradex_ai.providers.nvidia_provider import NvidiaProvider
    assert isinstance(client, GroqProvider if provider == "GROQ" else NvidiaProvider)
    sample = asyncio.run(registry.resolve(name, mock=True).complete(task(role)))
    sample.model_version = "test-" + name
    calls = []

    def handler(request):
        calls.append(str(request.url))
        body = json.loads(request.content)
        assert request.headers["Authorization"] == "Bearer fixture-" + name
        assert body["model"] == sample.model_version
        assert set(body) == {"model", "messages"}
        assert load_prompt(Agent(name)) in body["messages"][0]["content"]
        assert "fixture-" not in str(body)
        return 200, {"choices": [{"finish_reason": "stop", "index": 0,
                       "message": {"role": "assistant", "content": sample.model_dump_json()}}]}

    intercept(monkeypatch, provider, handler)
    result = asyncio.run(client.complete(task(role)))
    endpoint = ("https://api.groq.com/openai/v1" if provider == "GROQ"
                else "https://integrate.api.nvidia.com/v1")
    assert calls == [endpoint + "/chat/completions"]
    assert result.agent_role == role


@pytest.mark.parametrize("name,role,provider", CASES)
def test_mock_and_missing_config(name, role, provider, isolated):
    assert "AgentOutput" in load_prompt(Agent(name))
    output = asyncio.run(registry.resolve(name, mock=True).complete(task(role)))
    assert output.status == "PARTIAL"
    if name == "STRATEGY_CRITIC":
        assert output.summary == "REVISE"
    with pytest.raises(ProviderError, match=f"{provider}_{name}_API_KEY"):
        registry.resolve(name)
    isolated[f"{provider}_{name}_API_KEY"] = "fixture"
    with pytest.raises(ProviderError, match=f"{provider}_{name}_MODEL"):
        registry.resolve(name)


@pytest.mark.parametrize("name,role,default", CASES)
def test_provider_override(name, role, default, isolated, monkeypatch):
    other = "NVIDIA" if default == "GROQ" else "GROQ"
    isolated[f"{name}_PROVIDER"] = other.lower()
    isolated[f"{default}_{name}_API_KEY"] = "unused"
    isolated[f"{default}_{name}_MODEL"] = "unused"
    assert registry.assignment(name).provider == other
    assert registry.resolve(role, mock=True).binding.provider == other
    with pytest.raises(ProviderError, match=f"{other}_{name}_API_KEY"):
        registry.resolve(role)
    test_dedicated_sdk_request(name, role, other, isolated, monkeypatch)


@pytest.mark.parametrize("target,role,provider", CASES)
def test_rotate_one_key(target, role, provider, isolated):
    for name, _, service in CASES:
        isolated[f"{service}_{name}_API_KEY"] = "fixture-" + name
        isolated[f"{service}_{name}_MODEL"] = "test-" + name
    before = {name: registry.resolve(name)._settings for name, _, _ in CASES}
    isolated[f"{provider}_{target}_API_KEY"] = "replacement"
    for name, _, _ in CASES:
        after = registry.resolve(name)._settings
        assert (after.key != before[name].key) == (name == target)
        assert after.model == before[name].model


def test_reject_cross_assignment(isolated):
    isolated.update(GROQ_RISK_RESEARCH_API_KEY="fixture", GROQ_RISK_RESEARCH_MODEL="test",
                    NVIDIA_HYPOTHESIS_API_KEY="fixture")
    with pytest.raises(ProviderError, match="reuse"):
        registry.resolve("RISK_RESEARCH")
    isolated.clear()
    isolated.update(GROQ_RISK_RESEARCH_API_KEY="fixture", GROQ_RISK_RESEARCH_MODEL="test",
                    GROQ_BASE_URL="https://integrate.api.nvidia.com/v1")
    with pytest.raises(ProviderError, match="endpoint"):
        registry.resolve("RISK_RESEARCH")
    with pytest.raises(ProviderError, match="mismatch"):
        asyncio.run(registry.resolve("HYPOTHESIS", mock=True).complete(task("NEWS_ANALYST")))


@pytest.mark.parametrize("payload,error", [("bad", "Malformed JSON"), ("{}", "Invalid AgentOutput")])
def test_bad_json(payload, error):
    with pytest.raises(ProviderError, match=error):
        parse_output(payload)


@pytest.mark.parametrize("name,role,provider", [CASES[0], CASES[-1]])
@pytest.mark.parametrize("status,error", [
    (401, "Authentication"), (403, "Access denied"), (429, "Rate limited"),
    (404, "Invalid model"), (503, "unavailable"), (408, "timeout"),
    (200, "Invalid provider response"), (0, "timeout"),
])
def test_errors(name, role, provider, status, error, isolated, monkeypatch):
    isolated[f"{provider}_{name}_API_KEY"] = "private-fixture"
    isolated[f"{provider}_{name}_MODEL"] = "test"
    calls = []

    def handler(request):
        calls.append(1)
        if not status:
            module = httpx if provider == "GROQ" else httpx2
            raise module.ReadTimeout("private-fixture", request=request)
        return status, {"error": "private-fixture"}

    intercept(monkeypatch, provider, handler)
    with pytest.raises(ProviderError, match=error) as failure:
        asyncio.run(registry.resolve(name).complete(task(role)))
    assert "private-fixture" not in str(failure.value)
    assert failure.value.__context__ is None
    assert len(calls) == 1


@pytest.mark.parametrize("field,value", [
    ("summary", "MAYBE"), ("agent_role", "NEWS_ANALYST"), ("task_id", "other"),
    ("model_version", "other"), ("prompt_version", "other"),
])
def test_reject_mismatched_output(field, value, monkeypatch):
    client = registry.resolve("STRATEGY_CRITIC", mock=True)
    sample = task("RISK_CRITIC")
    result = asyncio.run(client.complete(sample)).model_dump()
    result[field] = value

    async def mismatched_response(task, messages):
        return json.dumps(result)

    monkeypatch.setattr(client, "request", mismatched_response)
    with pytest.raises(ProviderError):
        asyncio.run(client.complete(sample))
