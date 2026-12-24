from uuid import UUID

from fastapi import APIRouter

from app.schemas.research import ResearchRun, ResearchRunCreate
from app.services import research_service

router = APIRouter(prefix="/api/v1/research-runs", tags=["Research runs"])


@router.post("", status_code=201)
def create_run(request: ResearchRunCreate) -> ResearchRun:
    return research_service.create_run(request)


@router.get("/{run_id}")
def get_run(run_id: UUID) -> ResearchRun:
    return research_service.get_run(run_id)
