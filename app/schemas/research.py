from typing import Annotated
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.workflows.state_machine import RunStatus

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, pattern=r"^[^\x00]+$")]


class ResearchRunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    objective: Text
    universe: list[Text] = Field(min_length=1)
    timeframe: Text = Field(max_length=50)

    @field_validator("universe")
    @classmethod
    def unique_assets(cls, assets: list[str]) -> list[str]:
        if len(set(assets)) != len(assets):
            raise ValueError("Duplicate instruments are not allowed")
        return assets


class ResearchRun(BaseModel):
    run_id: UUID
    objective: str
    universe: list[str]
    timeframe: str
    started_at: AwareDatetime
    status: RunStatus
    context_version: int = Field(ge=1)


class Finding(BaseModel):
    finding_id: UUID
    agent_type: str
    claim: str
    evidence_refs: list[object]
    confidence: float | None = Field(ge=0, le=1)
    created_at: AwareDatetime


class FindingsResponse(BaseModel):
    """Reserved for GET /api/v1/research-runs/{run_id}/findings."""
    run_id: UUID
    findings: list[Finding]
