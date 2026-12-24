"""Reference simple-moving-average crossover strategy."""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

from ..exceptions import ConfigurationError
from ..models import Signal, SignalAction
from .base import StrategyContext


@dataclass(frozen=True)
class SmaCrossoverConfig:
    """Structured configuration for the SMA crossover strategy."""

    fast_window: int = 10
    slow_window: int = 30
    trade_size: float = 100.0

    def __post_init__(self) -> None:
        if (
            not isinstance(self.fast_window, int)
            or isinstance(self.fast_window, bool)
            or self.fast_window <= 0
        ):
            raise ConfigurationError("fast_window must be a positive integer")
        if (
            not isinstance(self.slow_window, int)
            or isinstance(self.slow_window, bool)
            or self.slow_window <= 0
        ):
            raise ConfigurationError("slow_window must be a positive integer")
        if self.fast_window >= self.slow_window:
            raise ConfigurationError("fast_window must be smaller than slow_window")
        if (
            not isinstance(self.trade_size, (int, float))
            or isinstance(self.trade_size, bool)
            or not math.isfinite(float(self.trade_size))
            or self.trade_size <= 0
        ):
            raise ConfigurationError("trade_size must be finite and positive")


class SmaCrossoverStrategy:
    """Long-only moving-average crossover reference strategy.

    A BUY signal is produced when the fast SMA crosses above the slow SMA while
    the strategy is flat. A SELL signal is produced on a downward crossing while
    a long position is held. Signals are based on closes through the current bar
    and are therefore eligible for execution on the next bar only.
    """

    strategy_id = "sma_crossover"
    strategy_version = "1.0"

    def __init__(self, config: SmaCrossoverConfig | None = None) -> None:
        self.config = config or SmaCrossoverConfig()
        self._closes: deque[float] = deque(maxlen=self.config.slow_window)
        self._previous_fast: float | None = None
        self._previous_slow: float | None = None

    def on_start(self) -> None:
        self._closes.clear()
        self._previous_fast = None
        self._previous_slow = None

    def on_finish(self) -> None:
        return None

    def _make_signal(
        self,
        context: StrategyContext,
        action: SignalAction,
        quantity: float | None,
        reason: str,
    ) -> Signal:
        return Signal(
            symbol=context.symbol,
            action=action,
            timestamp=context.timestamp,
            bar_index=context.bar_index,
            quantity=quantity,
            reason=reason,
        )

    def on_bar(self, context: StrategyContext):
        self._closes.append(float(context.close))
        if len(self._closes) < self.config.slow_window:
            return ()

        closes = list(self._closes)
        fast_ma = sum(closes[-self.config.fast_window :]) / self.config.fast_window
        slow_ma = sum(closes) / self.config.slow_window

        signals: list[Signal] = []
        if self._previous_fast is not None and self._previous_slow is not None:
            crossed_up = self._previous_fast <= self._previous_slow and fast_ma > slow_ma
            crossed_down = self._previous_fast >= self._previous_slow and fast_ma < slow_ma
            if crossed_up and context.position_quantity <= 0:
                signals.append(
                    self._make_signal(
                        context,
                        SignalAction.BUY,
                        self.config.trade_size,
                        f"fast_sma_crossed_above_slow_sma:{fast_ma:.12g}>{slow_ma:.12g}",
                    )
                )
            elif crossed_down and context.position_quantity > 0:
                signals.append(
                    self._make_signal(
                        context,
                        SignalAction.SELL,
                        None,
                        f"fast_sma_crossed_below_slow_sma:{fast_ma:.12g}<{slow_ma:.12g}",
                    )
                )

        if not signals:
            signals.append(
                self._make_signal(
                    context,
                    SignalAction.HOLD,
                    None,
                    "no_crossover",
                )
            )

        self._previous_fast = fast_ma
        self._previous_slow = slow_ma
        return tuple(signals)
