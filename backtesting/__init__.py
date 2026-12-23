"""TradeX standalone quantitative backtesting engine."""

from .config import BacktestConfig, CommissionConfig, SlippageConfig, SpreadConfig
from .data import DataGap, DataSnapshot, MarketDataFeed, MarketDataView, validate_market_data
from .engine import BacktestEngine, ENGINE_VERSION, run_backtest
from .exceptions import (
    AccountingError,
    BacktestError,
    ConfigurationError,
    DataValidationError,
    ExecutionError,
    LookAheadError,
    OrderValidationError,
    StrategyError,
    UnsupportedFeatureError,
)
from .models import (
    BacktestStatus,
    Bar,
    EquityPoint,
    ExecutionRecord,
    GapPolicy,
    OrderRecord,
    OrderSide,
    OrderStatus,
    OrderType,
    PositionSnapshot,
    Signal,
    SignalAction,
    TradeRecord,
    WarningRecord,
)
from .performance import PerformanceMetrics
from .result import BacktestResult
from .strategy import (
    SmaCrossoverConfig,
    SmaCrossoverStrategy,
    Strategy,
    StrategyContext,
)

__all__ = [
    "AccountingError",
    "BacktestConfig",
    "BacktestEngine",
    "BacktestError",
    "BacktestResult",
    "BacktestStatus",
    "Bar",
    "CommissionConfig",
    "ConfigurationError",
    "DataGap",
    "DataSnapshot",
    "DataValidationError",
    "ENGINE_VERSION",
    "EquityPoint",
    "ExecutionError",
    "ExecutionRecord",
    "GapPolicy",
    "LookAheadError",
    "MarketDataFeed",
    "MarketDataView",
    "OrderRecord",
    "OrderSide",
    "OrderStatus",
    "OrderType",
    "OrderValidationError",
    "PerformanceMetrics",
    "PositionSnapshot",
    "Signal",
    "SignalAction",
    "SlippageConfig",
    "SmaCrossoverConfig",
    "SmaCrossoverStrategy",
    "SpreadConfig",
    "Strategy",
    "StrategyContext",
    "StrategyError",
    "TradeRecord",
    "UnsupportedFeatureError",
    "WarningRecord",
    "run_backtest",
    "validate_market_data",
]
