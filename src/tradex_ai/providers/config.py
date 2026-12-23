import os
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType

from dotenv import dotenv_values
from pydantic import SecretStr

from ..schemas import AgentRole


class ProviderError(Exception):
    """Public errors contain only safe categories and configuration names."""


class Agent(StrEnum):
    HYPOTHESIS = "HYPOTHESIS"
    MARKET_REGIME = "MARKET_REGIME"
    SIGNAL_DISCOVERY = "SIGNAL_DISCOVERY"
    RISK_RESEARCH = "RISK_RESEARCH"
    EVENT_INTERPRETATION = "EVENT_INTERPRETATION"
    STRATEGY_CRITIC = "STRATEGY_CRITIC"


ENDPOINTS = MappingProxyType({
    "GROQ": "https://api.groq.com/openai/v1",
    "NVIDIA": "https://integrate.api.nvidia.com/v1",
})


@dataclass(frozen=True)
class Assignment:
    agent: Agent
    role: AgentRole
    provider: str

    @property
    def key_var(self) -> str:
        return f"{self.provider}_{self.agent}_API_KEY"

    @property
    def model_var(self) -> str:
        return f"{self.provider}_{self.agent}_MODEL"


@dataclass(frozen=True)
class Settings:
    assignment: Assignment
    endpoint: str
    model: str
    key: SecretStr


def environment() -> dict[str, str]:
    local = dotenv_values(Path(".env"), interpolate=False)
    return {**{k: v for k, v in local.items() if v is not None}, **os.environ}


def configure(binding: Assignment, env: Mapping[str, str]) -> Settings:
    key = env.get(binding.key_var, "").strip()
    model = env.get(binding.model_var, "").strip()
    if not key or key.lower().startswith(("your_", "<", "replace_")):
        raise ProviderError(f"Missing {binding.key_var}")
    if not key.isascii() or not key.isprintable() or any(c.isspace() for c in key):
        raise ProviderError("Invalid API key format")
    if not model or model.lower().startswith(("gsk_", "nvapi-", "your_", "<", "replace_")) or any(c.isspace() for c in model):
        raise ProviderError(f"Missing or invalid {binding.model_var}")
    for provider in ENDPOINTS:
        for agent in Agent:
            name = f"{provider}_{agent}_API_KEY"
            secret = env.get(name, "").strip()
            if secret and (secret == model or (name != binding.key_var and secret == key)):
                raise ProviderError("Credential reuse or model misconfiguration")
    expected = ENDPOINTS[binding.provider]
    endpoint = env.get(f"{binding.provider}_BASE_URL", expected).rstrip("/")
    if endpoint != expected:
        raise ProviderError("Unexpected provider endpoint")
    return Settings(binding, endpoint, model, SecretStr(key))
