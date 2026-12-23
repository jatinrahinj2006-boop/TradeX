"""An explicit registry per application or test, with no default connector."""
from enum import StrEnum
from uuid import UUID

from app.data.providers.base import (
    MacroProvider, MarketDataProvider, NewsProvider, PortfolioProvider,
)
from app.schemas.ingestion import DataMode


class Category(StrEnum):
    MARKET = "MARKET"
    NEWS = "NEWS"
    MACRO = "MACRO"
    PORTFOLIO = "PORTFOLIO"


type Connector = MarketDataProvider | NewsProvider | MacroProvider | PortfolioProvider

_INTERFACES = {
    Category.MARKET: (MarketDataProvider, "fetch_bars"),
    Category.NEWS: (NewsProvider, "fetch_events"),
    Category.MACRO: (MacroProvider, "fetch_observations"),
    Category.PORTFOLIO: (PortfolioProvider, "fetch_portfolio"),
}


def _require_sample(mode: DataMode) -> None:
    if mode != DataMode.SAMPLE:
        raise ValueError("Only synthetic SAMPLE providers are supported")


class ProviderRegistry:
    def __init__(self) -> None:
        self._providers: dict[tuple[Category, UUID], Connector] = {}

    def register(self, category: Category, provider: Connector) -> None:
        category = Category(category)
        interface, method = _INTERFACES[category]
        if not isinstance(provider, interface) or not callable(getattr(provider, method)):
            raise TypeError("Provider does not implement the requested interface")
        _require_sample(provider.data_mode)
        if not isinstance(provider.source_id, UUID):
            raise TypeError("Provider source_id must be a UUID")
        key = category, provider.source_id
        if key in self._providers:
            raise ValueError("Provider already registered for this category and source")
        self._providers[key] = provider

    def resolve(self, category: Category, source_id: UUID, *, data_mode: DataMode) -> Connector:
        _require_sample(data_mode)
        provider = self._providers[Category(category), source_id]
        # A connector may have changed its configuration since registration.
        _require_sample(provider.data_mode)
        if provider.source_id != source_id:
            raise ValueError("Provider identity changed after registration")
        return provider
