"""Configuration objects for the TradeX backtesting engine."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from .exceptions import ConfigurationError
from .models import GapPolicy, serialize


ALLOWED_TIMESTAMP_UNITS = {"D", "h", "m", "s", "ms", "us", "ns"}

_BAR_FREQUENCY_RANGES: dict[str, tuple[float, float]] = {
    "minute": (20_000.0, 600_000.0),
    "hourly": (500.0, 20_000.0),
    "daily": (200.0, 400.0),
    "weekly": (20.0, 100.0),
}


class BarFrequency(str, Enum):
    """Explicit bar-frequency class for annualization validation."""

    MINUTE = "minute"
    HOURLY = "hourly"
    DAILY = "daily"
    WEEKLY = "weekly"


def infer_bar_frequency_class(bar_interval_seconds: float | None) -> str | None:
    """Classify an observed median bar interval into a coarse frequency class."""

    if bar_interval_seconds is None or not math.isfinite(float(bar_interval_seconds)):
        return None
    interval = float(bar_interval_seconds)
    if interval <= 0:
        return None
    if interval <= 15 * 60:
        return "minute"
    if interval <= 12 * 60 * 60:
        return "hourly"
    if interval <= 3 * 24 * 60 * 60:
        return "daily"
    if interval <= 14 * 24 * 60 * 60:
        return "weekly"
    return None


def validate_annualization_frequency(
    config: "BacktestConfig",
    bar_interval_seconds: float | None,
) -> tuple[tuple[str, str], ...]:
    """Validate configured annualization period against observed bar spacing.

    Raises :class:`ConfigurationError` for an explicit contradiction or a
    coarse frequency/period mismatch. Returns structured warning code/message
    pairs when timestamps are insufficient to verify the assumption.
    """

    if bar_interval_seconds is None:
        return (
            (
                "ANNUALIZATION_FREQUENCY_UNVERIFIED",
                "only one bar is available, so periods_per_year cannot be verified "
                "against the observed timestamp spacing",
            ),
        )

    observed = infer_bar_frequency_class(bar_interval_seconds)
    if config.bar_frequency is not None:
        expected = config.bar_frequency.value
        if observed != expected:
            raise ConfigurationError(
                f"configured bar_frequency={expected!r} does not match observed median "
                f"bar interval of {bar_interval_seconds:.6g} seconds "
                f"(classified as {observed or 'unknown'})"
            )
        category = expected
    else:
        if observed is None:
            return (
                (
                    "ANNUALIZATION_FREQUENCY_UNVERIFIED",
                    "observed median bar interval could not be classified; "
                    "periods_per_year was not validated",
                ),
            )
        category = observed

    low, high = _BAR_FREQUENCY_RANGES[category]
    periods = float(config.periods_per_year)
    if periods < low or periods > high:
        raise ConfigurationError(
            f"periods_per_year={periods:g} is inconsistent with an observed "
            f"{category} bar interval ({bar_interval_seconds:.6g}s); expected a value "
            f"in [{low:g}, {high:g}] for that frequency. Set periods_per_year explicitly "
            "for the market's trading calendar/session convention."
        )
    return ()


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
    market_calendar: str = "continuous"
    max_open_orders_per_symbol: int = 1
    cash_tolerance: float = 1e-9
    quantity_tolerance: float = 1e-9
    bar_frequency: BarFrequency | None = None
    timestamp_unit: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.commission, CommissionConfig):
            raise ConfigurationError("commission must be a CommissionConfig")
        if not isinstance(self.slippage, SlippageConfig):
            raise ConfigurationError("slippage must be a SlippageConfig")
        if not isinstance(self.spread, SpreadConfig):
            raise ConfigurationError("spread must be a SpreadConfig")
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
        if not isinstance(self.market_calendar, str) or self.market_calendar.strip().lower() not in {
            "continuous",
            "weekdays",
        }:
            raise ConfigurationError("market_calendar must be 'continuous' or 'weekdays'")
        object.__setattr__(self, "market_calendar", self.market_calendar.strip().lower())
        if (
            not isinstance(self.max_open_orders_per_symbol, int)
            or isinstance(self.max_open_orders_per_symbol, bool)
            or self.max_open_orders_per_symbol < 1
        ):
            raise ConfigurationError("max_open_orders_per_symbol must be an integer >= 1")
        _require_non_negative_finite("cash_tolerance", self.cash_tolerance)
        _require_non_negative_finite("quantity_tolerance", self.quantity_tolerance)
        if self.bar_frequency is not None:
            if isinstance(self.bar_frequency, str):
                try:
                    frequency = BarFrequency(self.bar_frequency.strip().lower())
                except ValueError as exc:
                    raise ConfigurationError(
                        "bar_frequency must be one of: "
                        + ", ".join(member.value for member in BarFrequency)
                    ) from exc
                object.__setattr__(self, "bar_frequency", frequency)
            elif not isinstance(self.bar_frequency, BarFrequency):
                raise ConfigurationError(
                    "bar_frequency must be a BarFrequency value or None"
                )
        if self.timestamp_unit is not None:
            if not isinstance(self.timestamp_unit, str) or self.timestamp_unit not in ALLOWED_TIMESTAMP_UNITS:
                raise ConfigurationError(
                    "timestamp_unit must be one of: "
                    + ", ".join(sorted(ALLOWED_TIMESTAMP_UNITS))
                )

    def to_dict(self) -> dict[str, Any]:
        return serialize(self)
