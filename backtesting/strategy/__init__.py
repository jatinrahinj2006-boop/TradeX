"""Strategy contracts, indicators, and reference implementations."""

from .base import Strategy, StrategyContext
from .indicators import sma
from .scheduled import ScheduledSignalStrategy
from .signal_plan import SignalPlan, SignalSeries
from .sma_crossover import SmaCrossoverConfig, SmaCrossoverStrategy

__all__ = [
    "ScheduledSignalStrategy",
    "SignalPlan",
    "SignalSeries",
    "SmaCrossoverConfig",
    "SmaCrossoverStrategy",
    "Strategy",
    "StrategyContext",
    "sma",
]
