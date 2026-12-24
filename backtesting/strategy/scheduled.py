"""Strategy adapter that replays an immutable precomputed signal series."""

from __future__ import annotations

from typing import Any

import pandas as pd

from ..data.validator import ValidatedMarketData, validate_market_data
from ..exceptions import SignalPlanError
from ..models import Signal, SignalAction
from .base import StrategyContext
from .signal_plan import SignalPlan, SignalSeries


class ScheduledSignalStrategy:
    """Replay a :class:`SignalSeries` through the existing Strategy protocol.

    The strategy contains no market-data access and no portfolio/accounting
    logic. It only resolves the plan scheduled for the current bar, validates
    symbol/timestamp alignment, and emits the corresponding engine
    :class:`Signal` so the existing OMS and event-driven engine remain the sole
    source of orders, executions, accounting, and performance.
    """

    strategy_version = "1.0"

    def __init__(
        self,
        series: SignalSeries,
        *,
        validate_against: ValidatedMarketData | pd.DataFrame | None = None,
        calendar: str = "continuous",
        timestamp_unit: str | None = None,
        reject_pyramiding: bool = True,
    ) -> None:
        if not isinstance(series, SignalSeries):
            raise SignalPlanError("series must be a SignalSeries instance")
        if not isinstance(reject_pyramiding, bool):
            raise SignalPlanError("reject_pyramiding must be a boolean")
        self._series = series
        self._reject_pyramiding = reject_pyramiding
        self._cursor = 0
        self._last_bar_index = -1
        self._long_intent = False

        if validate_against is not None:
            if isinstance(validate_against, ValidatedMarketData):
                validated = validate_against
            elif isinstance(validate_against, pd.DataFrame):
                validated = validate_market_data(
                    validate_against,
                    series.symbol,
                    calendar=calendar,
                    timestamp_unit=timestamp_unit,
                )
            else:
                raise SignalPlanError(
                    "validate_against must be a ValidatedMarketData or DataFrame"
                )
            series.validate_against(validated)
            self._validated_dataset: ValidatedMarketData | None = validated
        else:
            self._validated_dataset = None

    @property
    def strategy_id(self) -> str:
        return self._series.strategy_id

    @property
    def series(self) -> SignalSeries:
        return self._series

    @property
    def validated_dataset(self) -> ValidatedMarketData | None:
        return self._validated_dataset

    def validate_data(self, validated: ValidatedMarketData) -> None:
        """Hook used by the engine to enforce exact dataset alignment.

        This validates symbol, bar count, dataset hash, indices, and every
        scheduled timestamp before the first bar is evaluated, so a series can
        never be replayed against a different or modified dataset.
        """

        if not isinstance(validated, ValidatedMarketData):
            raise SignalPlanError("validated must be a ValidatedMarketData instance")
        self._series.validate_against(validated)
        self._validated_dataset = validated

    def get_config(self) -> dict[str, Any]:
        """Deterministic provenance config captured by the engine."""

        return {
            "wrapper": "ScheduledSignalStrategy",
            "source_strategy_id": self._series.strategy_id,
            "parameter_provenance": self._series.parameter_provenance,
            "signal_count": len(self._series.signals),
            "data_sha256": self._series.data_sha256,
            "bar_count": self._series.bar_count,
            "reject_pyramiding": self._reject_pyramiding,
        }

    def on_start(self) -> None:
        self._cursor = 0
        self._last_bar_index = -1
        self._long_intent = False

    def _make_signal(self, plan: SignalPlan, context: StrategyContext) -> Signal:
        return Signal(
            symbol=context.symbol,
            action=plan.action,
            timestamp=plan.timestamp,
            bar_index=plan.bar_index,
            quantity=plan.quantity,
            reason=plan.reason,
        )

    def on_bar(self, context: StrategyContext):
        if not isinstance(context.bar_index, int) or context.bar_index < 0:
            raise SignalPlanError("context bar_index must be a non-negative integer")
        if context.bar_index <= self._last_bar_index:
            raise SignalPlanError(
                "ScheduledSignalStrategy requires strictly increasing bar indices; "
                f"received {context.bar_index} after {self._last_bar_index}"
            )
        self._last_bar_index = context.bar_index

        if context.symbol != self._series.symbol:
            raise SignalPlanError(
                f"dataset symbol {context.symbol!r} does not match signal series "
                f"symbol {self._series.symbol!r}"
            )

        signals = self._series.signals
        if self._cursor < len(signals) and signals[self._cursor].bar_index < context.bar_index:
            missed = signals[self._cursor]
            raise SignalPlanError(
                f"scheduled signal for bar {missed.bar_index} was not evaluated before "
                f"bar {context.bar_index}"
            )
        if self._cursor >= len(signals) or signals[self._cursor].bar_index != context.bar_index:
            return ()

        plan = signals[self._cursor]
        self._cursor += 1
        if plan.symbol != context.symbol:
            raise SignalPlanError(
                f"scheduled signal symbol {plan.symbol!r} does not match current "
                f"symbol {context.symbol!r} at bar {context.bar_index}"
            )
        if plan.timestamp != context.timestamp:
            raise SignalPlanError(
                f"scheduled signal timestamp {plan.timestamp.isoformat()} does not "
                f"match bar {context.bar_index} timestamp "
                f"{context.timestamp.isoformat()}"
            )

        if plan.action is SignalAction.BUY:
            if self._reject_pyramiding and (
                context.position_quantity > 0 or self._long_intent
            ):
                # Avoid duplicate/pyramiding entries: the first scheduled entry
                # owns the long intent until a scheduled SELL resets it.
                return ()
            self._long_intent = True
            return (self._make_signal(plan, context),)
        if plan.action is SignalAction.SELL:
            self._long_intent = False
            return (self._make_signal(plan, context),)
        return (self._make_signal(plan, context),)

    def on_finish(self) -> None:
        if self._cursor < len(self._series.signals):
            first_unconsumed = self._series.signals[self._cursor]
            raise SignalPlanError(
                "scheduled signal references a bar beyond the evaluated dataset: "
                f"bar_index={first_unconsumed.bar_index}"
            )
        if (
            self._series.bar_count is not None
            and self._last_bar_index + 1 != self._series.bar_count
        ):
            raise SignalPlanError(
                f"signal series bar_count {self._series.bar_count} does not match "
                f"evaluated dataset bar count {self._last_bar_index + 1}"
            )
