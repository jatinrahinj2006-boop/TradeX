"""Strategy interface and read-only context definitions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, Sequence, runtime_checkable

from ..data.feed import MarketDataView
from ..models import Signal


@dataclass(frozen=True)
class StrategyContext:
    """Information available to a strategy at the close of the current bar.

    The context exposes only the bounded market-data view, current portfolio
    state, and current bar metadata. It contains no future observations.
    """

    symbol: str
    bar_index: int
    timestamp: datetime
    close: float
    view: MarketDataView
    position_quantity: float
    cash: float
    equity: float


@runtime_checkable
class Strategy(Protocol):
    """Protocol implemented by all TradeX strategies."""

    strategy_id: str

    def on_start(self) -> None:
        """Reset indicator/state before a backtest starts."""

    def on_bar(self, context: StrategyContext) -> Sequence[Signal] | Signal | None:
        """Evaluate visible data and return zero or more signals."""

    def on_finish(self) -> None:
        """Finalize strategy state after the last bar."""
