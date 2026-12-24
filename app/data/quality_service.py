"""Coordinate the four category validators without fetching or persisting data."""
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from pydantic import BaseModel

from app.data import coverage, portfolio_validation
from app.data.coverage import (
    CategoryValidationResult, ExpectedBar, MacroCoverage, MarketCoverage, NewsCoverage,
)
from app.data.normalization import RawRecord
from app.data.portfolio_validation import SnapshotCheck
from app.schemas.macro import MacroObservation
from app.schemas.market import MarketBar
from app.schemas.news import NewsEvent
from app.schemas.portfolio import PortfolioSnapshot
from app.schemas.quality import DataQualityReport
from app.schemas.quality_service import DataQualityRequest, ResearchReadyDataBundle


class DataNotResearchReadyError(ValueError):
    """The evaluation cannot supply a research-ready bundle."""


@dataclass(frozen=True, slots=True)
class DataQualityServiceResult:
    request: DataQualityRequest
    report: DataQualityReport
    market: CategoryValidationResult[MarketBar, tuple[MarketCoverage, ...]]
    news: CategoryValidationResult[NewsEvent, NewsCoverage]
    macro: CategoryValidationResult[MacroObservation, MacroCoverage]
    portfolio: CategoryValidationResult[PortfolioSnapshot, tuple[SnapshotCheck, ...]]
    bundle: ResearchReadyDataBundle | None

    @property
    def research_ready(self) -> bool:
        return self.report.research_ready


def _check_batch(batch: object) -> None:
    # Do not call iter() here: the category owns the single traversal.
    if isinstance(batch, (str, bytes, bytearray, memoryview, Mapping, BaseModel)) or not isinstance(
        batch, Iterable
    ):
        raise TypeError("Expected an iterable of observations or schedule entries")


def evaluate_data_quality(
    request: DataQualityRequest, *,
    market_records: Iterable[MarketBar | RawRecord],
    news_records: Iterable[NewsEvent | RawRecord],
    macro_records: Iterable[MacroObservation | RawRecord],
    portfolio_records: Iterable[PortfolioSnapshot | RawRecord],
    expected_bars: Iterable[ExpectedBar | RawRecord] | None = None,
) -> DataQualityServiceResult:
    """Evaluate one historical scope. Ordinary failures retain all four diagnostics."""
    request = DataQualityRequest.model_validate(request)
    for batch in (market_records, news_records, macro_records, portfolio_records):
        _check_batch(batch)
    if expected_bars is not None:
        _check_batch(expected_bars)

    window = request.window
    market = coverage.evaluate_market_coverage(
        market_records, window, instruments=request.instruments, timeframe=request.timeframe,
        expected_bars=expected_bars, source_id=request.market_source_id,
        adjustment_type=request.adjustment_type,
    )
    news = coverage.evaluate_news_coverage(
        news_records, window, instruments=request.instruments, source_id=request.news_source_id,
    )
    macro = coverage.evaluate_macro_coverage(
        macro_records, window, indicators=request.indicators, policy=request.policy,
        region=request.region, source_id=request.macro_source_id,
    )
    portfolio = portfolio_validation.validate_portfolio_snapshots(
        portfolio_records, window, portfolio_reference=request.portfolio_reference,
        policy=request.policy, source_id=request.portfolio_source_id,
    )
    report = DataQualityReport(
        window=window, policy=request.policy,
        categories=(market.report, news.report, macro.report, portfolio.report),
    )
    bundle = None
    if report.research_ready:
        bars = market.usable_records
        events = news.usable_records
        releases = macro.usable_records
        snapshots = portfolio.usable_records
        if bars is None or events is None or releases is None or snapshots is None:
            raise RuntimeError("Ready report disagrees with category usability")
        bundle = ResearchReadyDataBundle(
            request=request, market=bars, news=events, macro=releases,
            portfolio=snapshots, quality_report=report,
        )
    return DataQualityServiceResult(request, report, market, news, macro, portfolio, bundle)


def require_research_ready(result: DataQualityServiceResult) -> ResearchReadyDataBundle:
    """Return the gated bundle without reconstructing records from diagnostics."""
    bundle = result.bundle
    if (not result.report.research_ready or bundle is None
            or bundle.quality_report != result.report or bundle.request != result.request):
        raise DataNotResearchReadyError("No matching research-ready bundle is available")
    return bundle
