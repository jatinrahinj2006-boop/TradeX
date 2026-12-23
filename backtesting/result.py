"""Stable machine-readable backtest result contract."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .data.snapshot import DataSnapshot
from .models import (
    BacktestStatus,
    EquityPoint,
    ExecutionRecord,
    OrderRecord,
    PositionSnapshot,
    TradeRecord,
    WarningRecord,
    serialize,
)
from .performance.metrics import PerformanceMetrics


@dataclass(frozen=True)
class BacktestResult:
    """Stable output contract consumed by TradeX backend, Risk Gate, and UI."""

    run_id: str
    strategy_id: str
    initial_capital: float
    final_equity: float
    equity_curve: tuple[EquityPoint, ...]
    trades: tuple[TradeRecord, ...]
    orders: tuple[OrderRecord, ...]
    executions: tuple[ExecutionRecord, ...]
    total_return: float | None
    total_fees: float
    total_slippage: float
    assumptions: Mapping[str, Any]
    warnings: tuple[WarningRecord, ...]
    status: BacktestStatus
    metrics: PerformanceMetrics
    data_snapshot: DataSnapshot
    open_positions: tuple[PositionSnapshot, ...]

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-compatible nested dictionary."""

        return serialize(self)
