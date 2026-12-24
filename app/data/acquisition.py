"""Acquire synthetic provider observations without making quality decisions."""
from collections.abc import Callable
from dataclasses import dataclass
from inspect import getattr_static
from uuid import UUID

from app.data.registry import Category, Connector, ProviderRegistry, _INTERFACES
from app.schemas.ingestion import DataMode
from app.schemas.macro import MacroObservation
from app.schemas.market import MarketBar
from app.schemas.news import NewsEvent
from app.schemas.portfolio import PortfolioSnapshot
from app.schemas.quality_service import DataQualityRequest


class DataAcquisitionError(Exception):
    """Only category and failure classification may leave the provider boundary."""

    def __init__(self, category: Category, reason: str):
        self.category = category
        self.reason = reason
        super().__init__(f"{category.value}: {reason}")


@dataclass(frozen=True, slots=True)
class AcquiredResearchData:
    """Unvalidated observations for the central quality pipeline."""
    market_records: tuple[MarketBar, ...]
    news_records: tuple[NewsEvent, ...]
    macro_records: tuple[MacroObservation, ...]
    portfolio_records: tuple[PortfolioSnapshot, ...]


_OPERATIONAL_ERRORS = (LookupError, ValueError, OSError, RuntimeError)
_ACCESS_ERRORS = (*_OPERATIONAL_ERRORS, AttributeError)
_ABSENT = object()


def _verify(provider: Connector, category: Category, source_id: UUID) -> Callable:
    interface, method = _INTERFACES[category]
    try:
        if not isinstance(provider, interface):
            raise DataAcquisitionError(category, "provider mismatch")
        # Protocols allow no category. A declared descriptor must succeed
        # without an AttributeError being masked by a __getattr__ fallback.
        if getattr_static(provider, "category", _ABSENT) is _ABSENT:
            declared = getattr(provider, "category", _ABSENT)
        else:
            declared = type(provider).__getattribute__(provider, "category")
        # Required fields must exist on the instance or its class. Invoke
        # descriptors directly so __getattr__ cannot supply stale metadata.
        actual_source = object.__getattribute__(provider, "source_id")
        actual_mode = object.__getattribute__(provider, "data_mode")
        # The registry sees the public interface, which may be overridden.
        # Require it to agree with the declared values at every checkpoint.
        public_source = provider.source_id
        public_mode = provider.data_mode
        fetch = getattr(provider, method)
        if (not callable(fetch) or (declared is not _ABSENT and declared != category)
                or actual_source != source_id or actual_mode != DataMode.SAMPLE
                or public_source != actual_source or public_mode != actual_mode):
            raise DataAcquisitionError(category, "provider mismatch")
        return fetch
    except _ACCESS_ERRORS:
        raise DataAcquisitionError(category, "provider verification failed") from None


def acquire_research_data(
    registry: ProviderRegistry, request: DataQualityRequest,
) -> AcquiredResearchData:
    """Resolve the entire scope before fetching. Empty tuples are successful batches."""
    request = DataQualityRequest.model_validate(request)
    window = request.window
    sources = {
        Category.MARKET: request.market_source_id,
        Category.NEWS: request.news_source_id,
        Category.MACRO: request.macro_source_id,
        Category.PORTFOLIO: request.portfolio_source_id,
    }
    providers = {}
    for category, source_id in sources.items():
        try:
            provider = registry.resolve(category, source_id, data_mode=window.data_mode)
        except _ACCESS_ERRORS:
            raise DataAcquisitionError(category, "provider resolution failed") from None
        _verify(provider, category, source_id)
        providers[category] = provider

    def fetch(category: Category, **scope):
        provider = providers[category]
        method = _verify(provider, category, sources[category])
        try:
            result = method(window=window, **scope)
        except _OPERATIONAL_ERRORS:
            raise DataAcquisitionError(category, "provider fetch failed") from None
        _verify(provider, category, sources[category])
        if category == Category.PORTFOLIO:
            if isinstance(result, PortfolioSnapshot):
                return (result,)
        elif isinstance(result, tuple):
            # Individual rows, including invalid ones, belong to quality accounting.
            return result
        raise DataAcquisitionError(category, "malformed provider response")

    return AcquiredResearchData(
        market_records=fetch(Category.MARKET, instruments=request.instruments, timeframe=request.timeframe),
        news_records=fetch(Category.NEWS, instruments=request.instruments),
        macro_records=fetch(Category.MACRO, indicators=request.indicators),
        portfolio_records=fetch(Category.PORTFOLIO, portfolio_reference=request.portfolio_reference),
    )
