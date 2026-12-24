"""Explicit, per-caller registration of trusted local research agents."""
from collections.abc import Callable
from dataclasses import dataclass

from app.agents.base import AgentRegistryError, ResearchAgent
from app.schemas.agents import EXECUTION_ORDER, AgentInput, AgentType, FindingDraft

type Execute = Callable[[AgentInput], tuple[FindingDraft, ...]]


def _inspect(agent: ResearchAgent) -> tuple[AgentType, str, Execute]:
    try:
        if not isinstance(agent, ResearchAgent):
            raise AgentRegistryError("Invalid agent interface")
        execute = getattr(agent, "execute")
        # A failed descriptor must not be rescued by __getattr__. Also
        # compare the public values used by a custom __getattribute__.
        role = object.__getattribute__(agent, "agent_type")
        version = object.__getattribute__(agent, "version")
        public_role, public_version = agent.agent_type, agent.version
    except (AttributeError, LookupError, OSError, ValueError, RuntimeError):
        raise AgentRegistryError("Agent inspection failed") from None
    if (type(role) is not AgentType or public_role is not role or not callable(execute)
            or type(version) is not str or type(public_version) is not str or version != public_version
            or not version or len(version) > 64 or version.strip() != version or "\x00" in version):
        raise AgentRegistryError("Invalid agent metadata")
    return role, version, execute


@dataclass(frozen=True, slots=True)
class Registration:
    agent_type: AgentType
    version: str
    agent: ResearchAgent

    def verify(self) -> Execute:
        role, version, execute = _inspect(self.agent)
        if (role, version) != (self.agent_type, self.version):
            raise AgentRegistryError("Registered agent identity changed")
        return execute


class AgentRegistry:
    def __init__(self) -> None:
        self._entries: dict[AgentType, Registration] = {}

    def register(self, agent: ResearchAgent) -> None:
        role, version, _ = _inspect(agent)
        if role in self._entries or any(entry.agent is agent for entry in self._entries.values()):
            raise AgentRegistryError("Duplicate agent")
        self._entries[role] = Registration(role, version, agent)

    def resolve(self, agent_type: AgentType) -> Registration:
        if type(agent_type) is not AgentType or agent_type not in self._entries:
            raise AgentRegistryError("Missing or unsupported agent")
        entry = self._entries[agent_type]
        entry.verify()
        return entry

    def resolve_all(self) -> tuple[Registration, ...]:
        return tuple(self.resolve(role) for role in EXECUTION_ORDER)
