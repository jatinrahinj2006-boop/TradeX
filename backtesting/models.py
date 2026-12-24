"""Shared enums, event types, and output records for the backtesting engine."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field, fields, is_dataclass
from datetime import date, datetime
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping


class SignalAction(str, Enum):
    """Trading signal actions emitted by strategies."""

    BUY = "buy"
    SELL = "sell"
    HOLD = "hold"


class OrderSide(str, Enum):
    """Order side."""

    BUY = "buy"
    SELL = "sell"


class OrderType(str, Enum):
    """Supported order types. Only MARKET is implemented initially."""

    MARKET = "market"


class OrderStatus(str, Enum):
    """Order lifecycle statuses."""

    CREATED = "created"
    SUBMITTED = "submitted"
    PENDING = "pending"
    FILLED = "filled"
    REJECTED = "rejected"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class BacktestStatus(str, Enum):
    """Final status of a backtest run."""

    COMPLETED = "completed"
    COMPLETED_WITH_WARNINGS = "completed_with_warnings"
    FAILED = "failed"


class GapPolicy(str, Enum):
    """How the data validator handles detected timestamp gaps."""

    WARN = "warn"
    RAISE = "raise"


def serialize(value: Any) -> Any:
    """Convert dataclasses, enums, datetimes, and containers to JSON-safe values."""

    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: serialize(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(key): serialize(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [serialize(item) for item in value]
    if isinstance(value, (set, frozenset)):
        serialized = [serialize(item) for item in value]
        return sorted(serialized, key=lambda item: json.dumps(item, sort_keys=True, default=str))
    if isinstance(value, float) and not math.isfinite(value):
        # Metrics expose undefined values as None. This guard keeps serialization
        # valid even if a downstream caller constructs an unusual record.
        return None
    return value


def freeze_value(value: Any) -> Any:
    """Recursively protect provenance containers from external mutation."""

    if isinstance(value, Mapping):
        return MappingProxyType(
            {str(key): freeze_value(item) for key, item in value.items()}
        )
    if isinstance(value, (list, tuple)):
        return tuple(freeze_value(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return frozenset(freeze_value(item) for item in value)
    return value


@dataclass(frozen=True)
class Signal:
    """A strategy signal. Signals are intents, not orders."""

    symbol: str
    action: SignalAction
    timestamp: datetime
    bar_index: int
    quantity: float | None = None
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return serialize(self)


@dataclass(frozen=True)
class Bar:
    """A single validated market-data bar."""

    index: int
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float

    def to_dict(self) -> dict[str, Any]:
        return serialize(self)


@dataclass(frozen=True)
class WarningRecord:
    """Structured warning emitted during validation, simulation, or diagnostics."""

    code: str
    message: str
    bar_index: int | None = None
    timestamp: datetime | None = None
    context: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return serialize(self)


@dataclass(frozen=True)
class EquityPoint:
    """Portfolio equity observation at a bar close."""

    timestamp: datetime
    bar_index: int
    cash: float
    market_value: float
    equity: float
    peak_equity: float
    drawdown: float

    def to_dict(self) -> dict[str, Any]:
        return serialize(self)


@dataclass(frozen=True)
class OrderRecord:
    """Stable output representation of an order."""

    order_id: str
    symbol: str
    side: OrderSide
    order_type: OrderType
    quantity: float
    created_at: datetime
    submitted_at: datetime | None
    signal_bar_index: int
    eligible_bar_index: int
    status: OrderStatus
    filled_quantity: float
    average_fill_price: float | None
    execution_id: str | None
    signal_reason: str
    rejection_reason: str | None

    def to_dict(self) -> dict[str, Any]:
        return serialize(self)


@dataclass(frozen=True)
class ExecutionRecord:
    """A simulated fill for an order."""

    execution_id: str
    order_id: str
    symbol: str
    side: OrderSide
    timestamp: datetime
    bar_index: int
    quantity: float
    reference_price: float
    execution_price: float
    slippage_per_share: float
    notional: float
    commission: float
    slippage_cost: float

    def to_dict(self) -> dict[str, Any]:
        return serialize(self)


@dataclass(frozen=True)
class TradeRecord:
    """A closed long round-trip trade (partial closes create separate records)."""

    trade_id: str
    symbol: str
    direction: str
    entry_timestamp: datetime | None
    entry_bar_index: int | None
    exit_timestamp: datetime
    exit_bar_index: int
    quantity: float
    entry_price: float
    exit_price: float
    gross_pnl: float
    entry_commission: float
    exit_commission: float
    total_commissions: float
    slippage_cost: float
    net_pnl: float

    def to_dict(self) -> dict[str, Any]:
        return serialize(self)


@dataclass(frozen=True)
class PositionSnapshot:
    """Marked-to-market open position for result output."""

    symbol: str
    quantity: float
    average_entry_price: float
    market_price: float
    market_value: float
    unrealized_gross_pnl: float
    unrealized_net_pnl: float
    entry_commissions_remaining: float

    def to_dict(self) -> dict[str, Any]:
        return serialize(self)
