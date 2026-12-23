"""Portfolio views, valuation results, and internal position state."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Mapping

from ..models import PositionSnapshot, serialize


@dataclass(frozen=True)
class PortfolioView:
    """Read-only portfolio state used for order and execution validation."""

    cash: float
    quantities: Mapping[str, float]

    def quantity(self, symbol: str) -> float:
        return float(self.quantities.get(symbol, 0.0))

    def to_dict(self):
        return serialize(self)


@dataclass(frozen=True)
class PortfolioValuation:
    """Marked-to-market portfolio valuation."""

    cash: float
    market_value: float
    equity: float
    positions: tuple[PositionSnapshot, ...]

    def to_dict(self):
        return serialize(self)


@dataclass
class PositionState:
    """Internal mutable position accounting state for one symbol."""

    symbol: str
    quantity: float = 0.0
    average_entry_price: float = 0.0
    entry_fees_remaining: float = 0.0
    entry_slippage_remaining: float = 0.0
    opened_at: datetime | None = None
    opened_bar_index: int | None = None
