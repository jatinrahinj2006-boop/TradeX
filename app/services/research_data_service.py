"""Bind validated observations to a collecting research run, with atomic persistence."""
from collections.abc import Iterable
from dataclasses import dataclass
from uuid import UUID

from app.data import quality_service
from app.data.coverage import ExpectedBar
from app.data.normalization import RawRecord
from app.repositories import research_repository, research_snapshot_repository
from app.schemas.macro import MacroObservation
from app.schemas.market import MarketBar
from app.schemas.news import NewsEvent
from app.schemas.portfolio import PortfolioSnapshot
from app.schemas.quality_service import DataQualityRequest
from app.schemas.research import ResearchRun
from app.schemas.research_data import ResearchDataContext
from app.schemas.research_snapshot import (
    ResearchSnapshotInvalid, build_research_snapshot, deserialize_snapshot,
)
from app.services import research_service
from app.workflows.state_machine import InvalidTransition, RunStatus


@dataclass(frozen=True, slots=True)
class ResearchPreparationResult:
    run_id: UUID
    context_version: int
    quality: quality_service.DataQualityServiceResult
    context: ResearchDataContext | None


def _validate_research_scope(
    run: ResearchRun, request: DataQualityRequest, expected_context_version: int,
    *, allow_created: bool = False,
) -> DataQualityRequest:
    if run.status != RunStatus.COLLECTING and not (allow_created and run.status == RunStatus.CREATED):
        raise InvalidTransition("Research preparation requires a collecting run")
    if type(expected_context_version) is not int or expected_context_version < 1:
        raise ValueError("Expected context version must be a positive integer")
    if run.context_version != expected_context_version:
        raise research_repository.ResearchConflict("Research context version changed")

    # Revalidate even unchecked model copies, including the SAMPLE-only window.
    request = DataQualityRequest.model_validate(request)
    if tuple(sorted(run.universe)) != request.instruments:
        raise ValueError("Instrument universe differs from the research run")
    if run.timeframe != request.timeframe:
        raise ValueError("Timeframe differs from the research run")
    return request


def prepare_research_data(
    run_id: UUID,
    request: DataQualityRequest,
    *,
    expected_context_version: int,
    market_records: Iterable[MarketBar | RawRecord],
    news_records: Iterable[NewsEvent | RawRecord],
    macro_records: Iterable[MacroObservation | RawRecord],
    portfolio_records: Iterable[PortfolioSnapshot | RawRecord],
    expected_bars: Iterable[ExpectedBar | RawRecord] | None = None,
) -> ResearchPreparationResult:
    """Evaluate supplied observations between two independent repository calls."""
    run = research_service.get_run(run_id)
    request = _validate_research_scope(run, request, expected_context_version)
    return _prepare_collecting_run(
        run, request, market_records=market_records, news_records=news_records,
        macro_records=macro_records, portfolio_records=portfolio_records, expected_bars=expected_bars,
    )


def _prepare_collecting_run(
    run: ResearchRun,
    request: DataQualityRequest,
    *,
    market_records: Iterable[MarketBar | RawRecord],
    news_records: Iterable[NewsEvent | RawRecord],
    macro_records: Iterable[MacroObservation | RawRecord],
    portfolio_records: Iterable[PortfolioSnapshot | RawRecord],
    expected_bars: Iterable[ExpectedBar | RawRecord] | None,
) -> ResearchPreparationResult:
    """Finalize against the original validated collecting run without a new read."""
    quality = quality_service.evaluate_data_quality(
        request, market_records=market_records, news_records=news_records,
        macro_records=macro_records, portfolio_records=portfolio_records,
        expected_bars=expected_bars,
    )
    try:
        bundle = quality_service.require_research_ready(quality)
    except quality_service.DataNotResearchReadyError:
        if quality.report.research_ready:
            raise
        return ResearchPreparationResult(run.run_id, run.context_version, quality, None)

    context = ResearchDataContext(
        run_id=run.run_id, context_version=run.context_version,
        objective=run.objective, bundle=bundle,
    )
    # The repository compares this original status and version atomically.
    snapshot = build_research_snapshot(context, quality)
    research_snapshot_repository.save_and_transition(run, snapshot)
    return ResearchPreparationResult(run.run_id, run.context_version, quality, context)


def recover_research_data(
    run_id: UUID, *, expected_context_version: int,
) -> ResearchPreparationResult:
    """Read only the committed active version without acquiring or selecting data."""
    stored = research_snapshot_repository.get_snapshot(run_id, expected_context_version)
    snapshot = deserialize_snapshot(
        stored.payload, stored.payload_sha256, schema_version=stored.schema_version,
    )
    run = stored.run
    context = snapshot.context
    if not snapshot.matches_run(run):
        raise ResearchSnapshotInvalid("Snapshot differs from current research run")
    return ResearchPreparationResult(run.run_id, run.context_version, snapshot.quality, context)
