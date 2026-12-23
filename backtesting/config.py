"""Configuration objects for the TradeX backtesting engine."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from .exceptions import ConfigurationError
from .models import GapPolicy, serialize


def _require_non_negative_finite(name: str, value: float) -> None:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ConfigurationError(f"{name} must be a number")
    if not math.isfinite(float(value)) or float(value) < 0:
        raise ConfigurationError(f"{name} must be finite and non-negative")


@dataclass(frozen=True)
class CommissionConfig:
    """Commission assumptions.

    model:
        ``none``: zero commission.
        ``fixed``: fixed amount per filled order.
        ``percent``: ``notional * rate`` with optional minimum.
    """

    model: str = "none"
    fixed_amount: float = 0.0
    rate: float = 0.0
    minimum: float = 0.0

    def __post_init__(self) -> None:
        normalized = self.model.strip().lower()
        if normalized not in {"none", "fixed", "percent"}:
            raise ConfigurationError(
                f"commission.model must be one of 'none', 'fixed', 'percent'; got {self.model!r}"
            )
        object.__setattr__(self, "model", normalized)
        _require_non_negative_finite("commission.fixed_amount", self.fixed_amount)
        _require_non_negative_finite("commission.rate", self.rate)
        _require_non_negative_finite("commission.minimum", self.minimum)
        if normalized == "none" and (
            self.fixed_amount != 0.0 or self.rate != 0.0 or self.minimum != 0.0
        ):
            raise ConfigurationError(
                "commission parameters must be zero when commission.model is 'none'"
            )
        if normalized == "fixed":
            if self.fixed_amount == 0.0:
                raise ConfigurationError("commission.fixed_amount must be positive for 'fixed'")
            if self.rate != 0.0 or self.minimum != 0.0:
                raise ConfigurationError(
                    "commission.rate and commission.minimum must be zero for 'fixed'"
                )
        if normalized == "percent":
            if self.rate == 0.0:
                raise ConfigurationError("commission.rate must be positive for 'percent'")
            if self.fixed_amount != 0.0:
                raise ConfigurationError(
                    "commission.fixed_amount must be zero for 'percent'"
                )

    def to_dict(self) -> dict[str, Any]:
        return serialize(self)


@dataclass(frozen=True)
class SlippageConfig:
    """Adverse price slippage assumptions."""

    bps: float = 0.0
    per_share: float = 0.0

    def __post_init__(self) -> None:
        _require_non_negative_finite("slippage.bps", self.bps)
        _require_non_negative_finite("slippage.per_share", self.per_share)

    def to_dict(self) -> dict[str, Any]:
        return serialize(self)


@dataclass(frozen=True)
class SpreadConfig:
    """Half-spread assumption in basis points of the reference price."""

    half_spread_bps: float = 0.0

    def __post_init__(self) -> None:
        _require_non_negative_finite("spread.half_spread_bps", self.half_spread_bps)

    def to_dict(self) -> dict[str, Any]:
        return serialize(self)


@dataclass(frozen=True)
class BacktestConfig:
    """Complete explicit configuration for a deterministic backtest run."""

    initial_capital: float
    commission: CommissionConfig = field(default_factory=CommissionConfig)
    slippage: SlippageConfig = field(default_factory=SlippageConfig)
    spread: SpreadConfig = field(default_factory=SpreadConfig)
    periods_per_year: float = 252.0
    risk_free_rate_annual: float = 0.0
    gap_policy: GapPolicy = GapPolicy.WARN
    gap_factor: float = 2.0
    max_open_orders_per_symbol: int = 1
    cash_tolerance: float = 1e-9

    def __post_init__(self) -> None:
        if not isinstance(self.initial_capital, (int, float)) or isinstance(
            self.initial_capital, bool
        ):
            raise ConfigurationError("initial_capital must be a number")
        if not math.isfinite(float(self.initial_capital)) or self.initial_capital <= 0:
            raise ConfigurationError("initial_capital must be finite and positive")
        if not isinstance(self.periods_per_year, (int, float)) or isinstance(
            self.periods_per_year, bool
        ):
            raise ConfigurationError("periods_per_year must be a number")
        if not math.isfinite(float(self.periods_per_year)) or self.periods_per_year <= 0:
            raise ConfigurationError("periods_per_year must be finite and positive")
        if not isinstance(self.risk_free_rate_annual, (int, float)) or isinstance(
            self.risk_free_rate_annual, bool
        ):
            raise ConfigurationError("risk_free_rate_annual must be a number")
        if not math.isfinite(float(self.risk_free_rate_annual)) or self.risk_free_rate_annual <= -1:
            raise ConfigurationError("risk_free_rate_annual must be finite and greater than -1")
        if not isinstance(self.gap_policy, GapPolicy):
            raise ConfigurationError("gap_policy must be a GapPolicy value")
        if not isinstance(self.gap_factor, (int, float)) or isinstance(self.gap_factor, bool):
            raise ConfigurationError("gap_factor must be a number")
        if not math.isfinite(float(self.gap_factor)) or self.gap_factor <= 1.0:
            raise ConfigurationError("gap_factor must be finite and greater than 1")
        if (
            not isinstance(self.max_open_orders_per_symbol, int)
            or isinstance(self.max_open_orders_per_symbol, bool)
            or self.max_open_orders_per_symbol < 1
        ):
            raise ConfigurationError("max_open_orders_per_symbol must be an integer >= 1")
        _require_non_negative_finite("cash_tolerance", self.cash_tolerance)

    def to_dict(self) -> dict[str, Any]:
        return serialize(self)
