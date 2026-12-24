"""Fixed synthetic observations. All selection windows include both availability bounds."""
import json
from pathlib import Path
from uuid import UUID

from app.data.registry import Category, ProviderRegistry
from app.schemas.ingestion import DataMode, DataWindow, Observation
from app.schemas.macro import MacroObservation
from app.schemas.market import MarketBar
from app.schemas.news import NewsEvent
from app.schemas.portfolio import PortfolioSnapshot

_SAMPLES = Path(__file__).resolve().parents[1] / "samples"


class _SampleProvider[T: Observation]:
    data_mode = DataMode.SAMPLE
    source_id: UUID
    category: Category
    model: type[T]

    def __init__(self) -> None:
        path = _SAMPLES / f"{self.category.value.lower()}.json"
        rows = json.loads(path.read_text(encoding="utf-8"))
        records = [self.model(source_id=self.source_id, **row) for row in rows]
        self._records = tuple(sorted(records, key=lambda r: (r.available_at, r.source_reference)))

    def _eligible(self, window: DataWindow) -> tuple[T, ...]:
        if window.data_mode != DataMode.SAMPLE or self.data_mode != DataMode.SAMPLE:
            raise ValueError("Synthetic providers require SAMPLE mode")
        return tuple(r for r in self._records if window.range_start <= r.available_at <= window.as_of)


class SampleMarketDataProvider(_SampleProvider[MarketBar]):
    source_id = UUID("59132d7e-fb4b-4ed3-8810-000000000001")
    category = Category.MARKET
    model = MarketBar

    def fetch_bars(
        self, *, instruments: tuple[str, ...], timeframe: str, window: DataWindow
    ) -> tuple[MarketBar, ...]:
        return tuple(bar for bar in self._eligible(window)
                     if bar.instrument in instruments and bar.timeframe == timeframe)


class SampleNewsProvider(_SampleProvider[NewsEvent]):
    source_id = UUID("59132d7e-fb4b-4ed3-8810-000000000002")
    category = Category.NEWS
    model = NewsEvent

    def fetch_events(
        self, *, instruments: tuple[str, ...], window: DataWindow
    ) -> tuple[NewsEvent, ...]:
        requested = set(instruments)
        return tuple(event for event in self._eligible(window)
                     if requested.intersection(event.instruments))


class SampleMacroProvider(_SampleProvider[MacroObservation]):
    source_id = UUID("59132d7e-fb4b-4ed3-8810-000000000003")
    category = Category.MACRO
    model = MacroObservation

    def fetch_observations(
        self, *, indicators: tuple[str, ...], window: DataWindow
    ) -> tuple[MacroObservation, ...]:
        """Return all eligible releases, including historical revisions."""
        return tuple(row for row in self._eligible(window) if row.indicator_code in indicators)


class SamplePortfolioProvider(_SampleProvider[PortfolioSnapshot]):
    source_id = UUID("59132d7e-fb4b-4ed3-8810-000000000004")
    category = Category.PORTFOLIO
    model = PortfolioSnapshot

    def fetch_portfolio(
        self, *, portfolio_reference: str, window: DataWindow
    ) -> PortfolioSnapshot:
        for snapshot in reversed(self._eligible(window)):
            if snapshot.portfolio_reference == portfolio_reference:
                return snapshot
        raise LookupError("No matching sample portfolio in the requested window")


def build_sample_registry() -> ProviderRegistry:
    """Explicit opt-in. Importing this module does not register or load providers."""
    registry = ProviderRegistry()
    for provider in (SampleMarketDataProvider(), SampleNewsProvider(),
                     SampleMacroProvider(), SamplePortfolioProvider()):
        registry.register(provider.category, provider)
    return registry
