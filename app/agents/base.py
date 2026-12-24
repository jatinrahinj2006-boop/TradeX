"""Trusted local implementations only. The Protocol is not a sandbox."""
from typing import Protocol, runtime_checkable

from app.schemas.agents import AgentInput, AgentType, FindingDraft


class AgentRegistryError(ValueError):
    """The registered agent set cannot be trusted for this execution."""


class AgentExecutionError(Exception):
    """An expected operational failure reported by an agent."""


class AgentOutputError(ValueError):
    """An agent returned unusable research output."""


class AgentBatchNotReadyError(ValueError):
    """The recovered context or execution batch cannot supply research."""


@runtime_checkable
class ResearchAgent(Protocol):
    @property
    def agent_type(self) -> AgentType: ...

    @property
    def version(self) -> str: ...

    def execute(self, request: AgentInput) -> tuple[FindingDraft, ...]: ...
