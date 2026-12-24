"""Normalize individual records without selecting, filtering or combining them."""
from collections.abc import Mapping
from decimal import Decimal

from app.schemas.ingestion import Contract
from app.schemas.macro import MacroObservation
from app.schemas.market import MarketBar
from app.schemas.news import NewsEvent
from app.schemas.portfolio import PortfolioSnapshot, Position

type RawRecord = Mapping[str, object]


def _fields[T: Contract](record: T | RawRecord, model: type[T]) -> dict[str, object]:
    if not isinstance(record, (model, Mapping)):
        raise TypeError(f"Expected a mapping or {model.__name__}")

    # Copy Python values directly, retaining Decimal scale and opaque source IDs.
    # Passing the instance itself to model_validate could skip validation.
    values = dict(record)
    for name, field in model.model_fields.items():
        value = values.get(name)
        if field.annotation is Decimal and isinstance(value, (float, bool)):
            raise ValueError(f"{name} requires an exact decimal string, Decimal or integer")
        if name in ("currency", "base_currency") and isinstance(value, str):
            values[name] = value.strip().upper()
    return values


def normalize_market_bar(record: MarketBar | RawRecord) -> MarketBar:
    return MarketBar.model_validate(_fields(record, MarketBar))


def normalize_news_event(record: NewsEvent | RawRecord) -> NewsEvent:
    values = _fields(record, NewsEvent)
    if "instruments" in values and not isinstance(values["instruments"], (list, tuple)):
        raise TypeError("Expected an ordered list or tuple of instruments")
    return NewsEvent.model_validate(values)


def normalize_macro_observation(record: MacroObservation | RawRecord) -> MacroObservation:
    return MacroObservation.model_validate(_fields(record, MacroObservation))


def normalize_position(record: Position | RawRecord) -> Position:
    return Position.model_validate(_fields(record, Position))


def normalize_portfolio_snapshot(record: PortfolioSnapshot | RawRecord) -> PortfolioSnapshot:
    values = _fields(record, PortfolioSnapshot)
    if "positions" in values:
        positions = values["positions"]
        if not isinstance(positions, (list, tuple)):
            raise TypeError("Expected an ordered list or tuple of positions")
        # Rebuild nested records too, including previously constructed Position instances.
        values["positions"] = tuple(_fields(item, Position) for item in positions)
    return PortfolioSnapshot.model_validate(values)
