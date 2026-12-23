"""Structural interfaces for synchronous, offline data providers."""
from typing import Protocol, runtime_checkable
from uuid import UUID

from app.schemas.ingestion import DataMode, DataWindow
from app.schemas.macro import MacroObservation
from app.schemas.market import MarketBar
from app.schemas.news import NewsEvent
from app.schemas.portfolio import PortfolioSnapshot


class Provider(Protocol):
    @property
    def source_id(self) -> UUID: ...

    @property
    def data_mode(self) -> DataMode: ...


@runtime_checkable
class MarketDataProvider(Provider, Protocol):
    def fetch_bars(
        self, *, instruments: tuple[str, ...], timeframe: str, window: DataWindow
    ) -> tuple[MarketBar, ...]: ...


@runtime_checkable
class NewsProvider(Provider, Protocol):
    def fetch_events(
        self, *, instruments: tuple[str, ...], window: DataWindow
    ) -> tuple[NewsEvent, ...]: ...


@runtime_checkable
class MacroProvider(Provider, Protocol):
    def fetch_observations(
        self, *, indicators: tuple[str, ...], window: DataWindow
    ) -> tuple[MacroObservation, ...]: ...


@runtime_checkable
class PortfolioProvider(Provider, Protocol):
    def fetch_portfolio(
        self, *, portfolio_reference: str, window: DataWindow
    ) -> PortfolioSnapshot: ...
