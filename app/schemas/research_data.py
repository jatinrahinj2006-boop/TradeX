"""Research inputs bound to one run revision by the research data service."""
from uuid import UUID

from pydantic import Field, field_validator

from app.schemas.ingestion import Contract, Label
from app.schemas.quality_service import ResearchReadyDataBundle


class ResearchDataContext(Contract):
    """Use prepare_research_data to establish validation and lifecycle approval."""
    run_id: UUID
    context_version: int = Field(strict=True, ge=1)
    objective: Label
    bundle: ResearchReadyDataBundle

    @field_validator("bundle")
    @classmethod
    def require_ready_report(cls, bundle: ResearchReadyDataBundle) -> ResearchReadyDataBundle:
        if not bundle.quality_report.research_ready:
            raise ValueError("Research requires a passing quality gate")
        return bundle
