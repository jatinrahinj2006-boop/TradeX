"""Explicit synchronous collection for new and retryable research runs."""
from collections.abc import Iterable
from uuid import UUID

from app.data import acquisition, coverage, quality_service
from app.data.normalization import RawRecord
from app.data.registry import ProviderRegistry
from app.repositories import research_repository
from app.schemas.quality_service import DataQualityRequest
from app.services import research_data_service as preparation, research_service
from app.workflows.state_machine import RunStatus


def collect_and_prepare_research_data(
    run_id: UUID,
    request: DataQualityRequest,
    *,
    expected_context_version: int,
    registry: ProviderRegistry,
    expected_bars: Iterable[coverage.ExpectedBar | RawRecord] | None = None,
) -> preparation.ResearchPreparationResult:
    """Acquire once per attempt. Recovery is a separate, provider-free operation."""
    run = research_service.get_run(run_id)
    request = preparation._validate_research_scope(
        run, request, expected_context_version, allow_created=True,
    )
    if expected_bars is not None:
        # Validate before changing state. Freeze the caller's schedule in one pass.
        quality_service._check_batch(expected_bars)
        schedule = coverage._schedule(
            expected_bars, request.instruments, request.timeframe, request.window,
        )
        expected_bars = tuple(slot for slots in schedule.values() for slot in slots)

    if run.status == RunStatus.CREATED:
        collecting = research_repository.transition(run, RunStatus.COLLECTING)
        if collecting != run.model_copy(update={"status": RunStatus.COLLECTING}):
            raise research_repository.ResearchConflict("Research scope changed during collection start")
        run = collecting

    data = acquisition.acquire_research_data(registry, request)
    return preparation._prepare_collecting_run(
        run, request, market_records=data.market_records, news_records=data.news_records,
        macro_records=data.macro_records, portfolio_records=data.portfolio_records,
        expected_bars=expected_bars,
    )
