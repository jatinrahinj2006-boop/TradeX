from uuid import UUID

from app.repositories import research_repository
from app.schemas.research import ResearchRun, ResearchRunCreate
from app.workflows.state_machine import InvalidTransition, RunStatus


class RunNotFound(Exception):
    pass


def create_run(request: ResearchRunCreate) -> ResearchRun:
    return research_repository.create(request)


def get_run(run_id: UUID) -> ResearchRun:
    run = research_repository.get(run_id)
    if run is None:
        raise RunNotFound()
    return run


def transition_run(run_id: UUID, target: RunStatus) -> ResearchRun:
    """Internal only. No workflow execution or public transition endpoint."""
    if target == RunStatus.RESEARCHING:
        raise InvalidTransition("Use prepare_research_data to enter RESEARCHING")
    return research_repository.transition(get_run(run_id), target)
