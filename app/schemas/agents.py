"""Immutable research-only contracts. No persistence or execution side effects."""
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Self
from uuid import UUID

from pydantic import Field, model_validator

from app.data.registry import Category
from app.schemas.ingestion import Contract, DataMode, DataWindow, Label, Timestamp
from app.schemas.macro import MacroObservation
from app.schemas.market import MarketBar
from app.schemas.news import NewsEvent
from app.schemas.portfolio import PortfolioSnapshot


class AgentType(StrEnum):
    HYPOTHESIS = "HYPOTHESIS"
    MARKET_REGIME = "MARKET_REGIME"
    SIGNAL_DISCOVERY = "SIGNAL_DISCOVERY"
    RISK_RESEARCH = "RISK_RESEARCH"
    EVENT_INTERPRETATION = "EVENT_INTERPRETATION"
    STRATEGY_CRITIC = "STRATEGY_CRITIC"


EXECUTION_ORDER = (
    AgentType.HYPOTHESIS, AgentType.MARKET_REGIME, AgentType.SIGNAL_DISCOVERY,
    AgentType.RISK_RESEARCH, AgentType.EVENT_INTERPRETATION, AgentType.STRATEGY_CRITIC,
)
MAX_FINDINGS = 100
Version = Annotated[int, Field(strict=True, ge=1)]
AgentVersion = Annotated[Label, Field(max_length=64)]
Confidence = Annotated[Decimal, Field(strict=True, allow_inf_nan=False, ge=0, le=1, decimal_places=3)]


class AgentExecutionStatus(StrEnum):
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"


class FailureCode(StrEnum):
    EXECUTION_FAILED = "EXECUTION_FAILED"
    INVALID_OUTPUT = "INVALID_OUTPUT"
    UPSTREAM_FAILED = "UPSTREAM_FAILED"


@dataclass(frozen=True, slots=True)
class AgentResearchContext:
    """Projection from trusted recovery. Keep the original typed records intact."""
    run_id: UUID
    context_version: int
    objective: str
    window: DataWindow
    instruments: tuple[str, ...]
    timeframe: str
    market: tuple[MarketBar, ...]
    news: tuple[NewsEvent, ...]
    macro: tuple[MacroObservation, ...]
    portfolio: tuple[PortfolioSnapshot, ...]


class EvidenceReference(Contract):
    run_id: UUID
    context_version: Version
    window: DataWindow
    category: Category
    source_id: UUID
    source_reference: str = Field(pattern=r"\S")
    revision_number: Version
    available_at: Timestamp
    observation_digest: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def eligible(self) -> Self:
        if not self.window.range_start <= self.available_at <= self.window.as_of:
            raise ValueError("Evidence outside research window")
        return self


class FindingDraft(Contract):
    claim: Label = Field(max_length=4000)
    evidence_refs: tuple[EvidenceReference, ...] = Field(min_length=1, max_length=100)
    confidence: Confidence | None = None
    related_finding_ids: tuple[UUID, ...] = Field(default=(), max_length=500)

    @model_validator(mode="after")
    def unique_refs(self) -> Self:
        for refs in (self.evidence_refs, self.related_finding_ids):
            if len(set(refs)) != len(refs):
                raise ValueError("Duplicate reference")
        return self


class AgentFinding(FindingDraft):
    finding_id: UUID
    run_id: UUID
    context_version: Version
    agent_type: AgentType
    agent_version: AgentVersion
    as_of: Timestamp

    @model_validator(mode="after")
    def check_scope(self) -> Self:
        if self.related_finding_ids and self.agent_type != AgentType.STRATEGY_CRITIC:
            raise ValueError("Only the critic receives upstream findings")
        for ref in self.evidence_refs:
            if (ref.run_id != self.run_id or ref.context_version != self.context_version
                    or ref.window != self.evidence_refs[0].window or ref.window.as_of != self.as_of):
                raise ValueError("Evidence scope mismatch")
        return self


@dataclass(frozen=True, slots=True)
class AgentInput:
    agent_type: AgentType
    context: AgentResearchContext
    catalogue: tuple[EvidenceReference, ...]
    upstream_findings: tuple[AgentFinding, ...] = ()


class AgentResult(Contract):
    run_id: UUID
    context_version: Version
    agent_type: AgentType
    agent_version: AgentVersion
    status: AgentExecutionStatus
    findings: tuple[AgentFinding, ...] = Field(default=(), max_length=MAX_FINDINGS)
    failure_code: FailureCode | None = None

    @model_validator(mode="after")
    def check_result(self) -> Self:
        if self.status == AgentExecutionStatus.SUCCESS:
            if self.failure_code is not None:
                raise ValueError("Successful result cannot have a failure code")
        elif self.findings or self.failure_code is None:
            raise ValueError("Unsuccessful result requires a code and no findings")
        if (self.status == AgentExecutionStatus.SKIPPED) != (self.failure_code == FailureCode.UPSTREAM_FAILED):
            raise ValueError("Only dependency failures skip execution")
        for item in self.findings:
            if (item.run_id, item.context_version, item.agent_type, item.agent_version) != (
                self.run_id, self.context_version, self.agent_type, self.agent_version
            ):
                raise ValueError("Finding does not belong to this result")
        return self


class AgentExecutionBatch(Contract):
    run_id: UUID
    context_version: Version
    as_of: Timestamp
    data_mode: DataMode
    results: tuple[AgentResult, ...]

    @model_validator(mode="after")
    def reconcile(self) -> Self:
        if self.data_mode != DataMode.SAMPLE or tuple(r.agent_type for r in self.results) != EXECUTION_ORDER:
            raise ValueError("Expected six ordered SAMPLE results")
        ids = set()
        for result in self.results:
            if (result.run_id, result.context_version) != (self.run_id, self.context_version):
                raise ValueError("Result scope mismatch")
            for finding in result.findings:
                if finding.as_of != self.as_of or finding.finding_id in ids:
                    raise ValueError("Invalid or duplicate batch finding")
                ids.add(finding.finding_id)
        failed = any(r.status == AgentExecutionStatus.FAILED for r in self.results[:-1])
        if self.skipped_agents != ((AgentType.STRATEGY_CRITIC,) if failed else ()):
            raise ValueError("Invalid dependency status")
        return self

    @property
    def failed_agents(self) -> tuple[AgentType, ...]:
        return tuple(r.agent_type for r in self.results if r.status == AgentExecutionStatus.FAILED)

    @property
    def skipped_agents(self) -> tuple[AgentType, ...]:
        return tuple(r.agent_type for r in self.results if r.status == AgentExecutionStatus.SKIPPED)

    @property
    def execution_complete(self) -> bool:
        return not self.failed_agents and not self.skipped_agents

    @property
    def usable_findings(self) -> tuple[AgentFinding, ...] | None:
        if not self.execution_complete:
            return None
        return tuple(f for result in self.results for f in result.findings)
