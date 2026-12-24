"""Vectorized signal generation and immutable signal-series contracts.

Vectorized signals are scheduling inputs only. They never compute portfolio
accounting, equity curves, commissions, slippage, or P&L; those remain the
exclusive responsibility of the event-driven ``backtesting`` engine.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from backtesting.data.validator import ValidatedMarketData, validate_market_data
from backtesting.exceptions import SignalPlanError
from backtesting.models import GapPolicy, SignalAction, freeze_value
from backtesting.strategy import SignalPlan, SignalSeries

from .indicators import sma


@dataclass(frozen=True)
class SmaCrossoverParams:
    """Validated parameters for vectorized SMA crossover signal generation."""

    fast_window: int = 10
    slow_window: int = 30
    trade_size: float = 100.0

    def __post_init__(self) -> None:
        if (
            not isinstance(self.fast_window, int)
            or isinstance(self.fast_window, bool)
            or self.fast_window <= 0
        ):
            raise ValueError("fast_window must be a positive integer")
        if (
            not isinstance(self.slow_window, int)
            or isinstance(self.slow_window, bool)
            or self.slow_window <= 0
        ):
            raise ValueError("slow_window must be a positive integer")
        if self.fast_window >= self.slow_window:
            raise ValueError("fast_window must be smaller than slow_window")
        if (
            not isinstance(self.trade_size, (int, float))
            or isinstance(self.trade_size, bool)
            or not math.isfinite(float(self.trade_size))
            or float(self.trade_size) <= 0
        ):
            raise ValueError("trade_size must be finite and positive")
        object.__setattr__(self, "trade_size", float(self.trade_size))

    def to_provenance(self) -> dict[str, Any]:
        return {
            "fast_window": int(self.fast_window),
            "slow_window": int(self.slow_window),
            "trade_size": float(self.trade_size),
        }


def _timestamp_at(frame: pd.DataFrame, index: int):
    return frame["timestamp"].iloc[index].to_pydatetime()


def generate_sma_crossover_signals(
    data: ValidatedMarketData,
    params: SmaCrossoverParams | None = None,
    *,
    fast_window: int | None = None,
    slow_window: int | None = None,
    trade_size: float | None = None,
    strategy_id: str = "sma_crossover",
) -> SignalSeries:
    """Generate a causal vectorized SMA-crossover :class:`SignalSeries`.

    The rule mirrors ``SmaCrossoverStrategy``: a BUY is scheduled when the fast
    SMA crosses above the slow SMA while flat, a SELL when it crosses below
    while long, and a HOLD is recorded on every other bar from the first bar
    where the slow window is fully warmed up. Signals are aligned to bar closes
    and become eligible for execution no earlier than the next bar because the
    existing engine/OMS enforces ``eligible_bar_index = signal_bar_index + 1``.
    """

    if not isinstance(data, ValidatedMarketData):
        raise SignalPlanError("data must be a ValidatedMarketData instance")
    if params is not None and any(
        value is not None for value in (fast_window, slow_window, trade_size)
    ):
        raise ValueError("supply either params or explicit window/trade_size values")
    if params is None:
        if fast_window is None or slow_window is None or trade_size is None:
            raise ValueError("fast_window, slow_window, and trade_size are required")
        params = SmaCrossoverParams(
            fast_window=fast_window,
            slow_window=slow_window,
            trade_size=trade_size,
        )
    elif not isinstance(params, SmaCrossoverParams):
        raise SignalPlanError("params must be an SmaCrossoverParams instance")
    if not isinstance(strategy_id, str) or not strategy_id.strip():
        raise SignalPlanError("strategy_id must be a non-empty string")

    frame = data.frame
    closes = frame["close"].to_numpy(dtype=float, copy=False)
    fast_values = sma(closes, params.fast_window)
    slow_values = sma(closes, params.slow_window)

    provenance = freeze_value(
        {
            "strategy_id": strategy_id,
            "indicator": "sma",
            "signal_rule": "fast_sma_crossover_slow_sma",
            **params.to_provenance(),
        }
    )

    bar_count = len(frame)
    valid = ~(np.isnan(fast_values) | np.isnan(slow_values))
    crossed_up = np.zeros(bar_count, dtype=bool)
    crossed_down = np.zeros(bar_count, dtype=bool)
    if bar_count > 1:
        previous_valid = valid[:-1]
        crossed_up[1:] = (
            valid[:-1]
            & valid[1:]
            & (fast_values[:-1] <= slow_values[:-1])
            & (fast_values[1:] > slow_values[1:])
        )
        crossed_down[1:] = (
            previous_valid
            & valid[1:]
            & (fast_values[:-1] >= slow_values[:-1])
            & (fast_values[1:] < slow_values[1:])
        )

    actions: list[SignalAction] = [SignalAction.HOLD] * bar_count
    quantities: list[float | None] = [None] * bar_count
    reasons: list[str] = ["no_crossover"] * bar_count
    long_intent = False
    for bar_index in np.flatnonzero(crossed_up | crossed_down):
        index = int(bar_index)
        fast_value = float(fast_values[index])
        slow_value = float(slow_values[index])
        if crossed_up[index] and not long_intent:
            actions[index] = SignalAction.BUY
            quantities[index] = params.trade_size
            long_intent = True
            reasons[index] = (
                f"fast_sma_crossed_above_slow_sma:"
                f"{fast_value:.12g}>{slow_value:.12g}"
            )
        elif crossed_down[index] and long_intent:
            actions[index] = SignalAction.SELL
            long_intent = False
            reasons[index] = (
                f"fast_sma_crossed_below_slow_sma:"
                f"{fast_value:.12g}<{slow_value:.12g}"
            )

    first_index = params.slow_window - 1
    plans: list[SignalPlan] = []
    for bar_index in range(first_index, bar_count):
        plans.append(
            SignalPlan(
                bar_index=bar_index,
                timestamp=_timestamp_at(frame, bar_index),
                symbol=data.symbol,
                action=actions[bar_index],
                quantity=quantities[bar_index],
                reason=reasons[bar_index],
                strategy_id=strategy_id,
                parameter_provenance=provenance,
            )
        )

    return SignalSeries(
        symbol=data.symbol,
        strategy_id=strategy_id,
        signals=tuple(plans),
        parameter_provenance=provenance,
        data_sha256=data.snapshot.sha256,
        bar_count=data.snapshot.row_count,
    )


def validate_signal_alignment(
    series: SignalSeries,
    data: ValidatedMarketData | pd.DataFrame,
    *,
    symbol: str | None = None,
    calendar: str = "continuous",
    timestamp_unit: str | None = None,
    gap_policy: GapPolicy = GapPolicy.WARN,
    gap_factor: float = 2.0,
) -> ValidatedMarketData:
    """Validate exact alignment of a signal series against a dataset.

    Accepts already-validated data or a DataFrame (validated with ``symbol`` or
    ``series.symbol`` and the supplied validation options). Returns the
    validated data object used for comparison. Raises :class:`SignalPlanError`
    on any symbol, hash, bar-count, index, or timestamp mismatch.
    """

    if not isinstance(series, SignalSeries):
        raise SignalPlanError("series must be a SignalSeries instance")
    if isinstance(data, ValidatedMarketData):
        validated = data
        if symbol is not None and validated.symbol != symbol:
            raise SignalPlanError(
                f"dataset symbol {validated.symbol!r} does not match requested "
                f"symbol {symbol!r}"
            )
    elif isinstance(data, pd.DataFrame):
        validated = validate_market_data(
            data,
            symbol or series.symbol,
            gap_policy=gap_policy,
            gap_factor=gap_factor,
            calendar=calendar,
            timestamp_unit=timestamp_unit,
        )
    else:
        raise SignalPlanError(
            "data must be a ValidatedMarketData or pandas DataFrame"
        )
    series.validate_against(validated)
    return validated


__all__ = [
    "SignalPlan",
    "SignalPlanError",
    "SignalSeries",
    "SmaCrossoverParams",
    "generate_sma_crossover_signals",
    "validate_signal_alignment",
]
