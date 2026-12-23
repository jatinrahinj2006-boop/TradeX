"""Structured exception hierarchy for the TradeX backtesting engine."""

from __future__ import annotations


class BacktestError(Exception):
    """Base class for all backtesting engine errors."""


class ConfigurationError(BacktestError):
    """Raised when backtest configuration is invalid or inconsistent."""


class DataValidationError(BacktestError):
    """Raised when input market data fails validation."""


class StrategyError(BacktestError):
    """Raised when a strategy violates the backtesting strategy contract."""


class SignalPlanError(BacktestError):
    """Raised when a precomputed signal plan/series is invalid or misaligned."""


class OrderValidationError(BacktestError):
    """Raised when an order lifecycle operation is invalid."""


class ExecutionError(BacktestError):
    """Raised when execution simulation encounters an unrecoverable error."""


class AccountingError(BacktestError):
    """Raised when portfolio accounting invariants are violated."""


class LookAheadError(DataValidationError):
    """Raised when a component attempts to access future market data."""


class UnsupportedFeatureError(BacktestError):
    """Raised when a configured or requested feature is intentionally unsupported."""
