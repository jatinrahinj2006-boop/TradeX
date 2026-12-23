"""Commission and adverse price-adjustment models."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Protocol

from ..config import CommissionConfig, SlippageConfig, SpreadConfig
from ..exceptions import ConfigurationError, ExecutionError
from ..models import OrderSide


class CommissionModel(Protocol):
    def calculate(self, quantity: float, price: float) -> float:
        """Return commission in quote currency for a full fill."""


@dataclass(frozen=True)
class NoCommission:
    def calculate(self, quantity: float, price: float) -> float:
        return 0.0


@dataclass(frozen=True)
class FixedCommission:
    amount: float

    def __post_init__(self) -> None:
        if not math.isfinite(float(self.amount)) or self.amount < 0:
            raise ConfigurationError("fixed commission amount must be finite and non-negative")

    def calculate(self, quantity: float, price: float) -> float:
        return float(self.amount)


@dataclass(frozen=True)
class PercentCommission:
    rate: float
    minimum: float = 0.0

    def __post_init__(self) -> None:
        if not math.isfinite(float(self.rate)) or self.rate < 0:
            raise ConfigurationError("percent commission rate must be finite and non-negative")
        if not math.isfinite(float(self.minimum)) or self.minimum < 0:
            raise ConfigurationError("percent commission minimum must be finite and non-negative")

    def calculate(self, quantity: float, price: float) -> float:
        return max(quantity * price * float(self.rate), float(self.minimum))


@dataclass(frozen=True)
class PriceAdjustmentModel:
    """Adverse slippage and spread adjustment relative to a reference price.

    Total basis points are ``slippage_bps + half_spread_bps`` and are applied
    adversely for both sides. Fixed per-share slippage is also adverse.
    """

    slippage_bps: float = 0.0
    slippage_per_share: float = 0.0
    half_spread_bps: float = 0.0

    def __post_init__(self) -> None:
        for name, value in (
            ("slippage_bps", self.slippage_bps),
            ("slippage_per_share", self.slippage_per_share),
            ("half_spread_bps", self.half_spread_bps),
        ):
            if not math.isfinite(float(value)) or value < 0:
                raise ConfigurationError(f"{name} must be finite and non-negative")

    def adjust(self, reference_price: float, side: OrderSide) -> float:
        if not math.isfinite(float(reference_price)) or reference_price <= 0:
            raise ExecutionError(f"invalid reference execution price: {reference_price}")
        total_bps = float(self.slippage_bps) + float(self.half_spread_bps)
        fraction = total_bps / 10_000.0
        fixed = float(self.slippage_per_share)
        if side is OrderSide.BUY:
            execution_price = reference_price * (1.0 + fraction) + fixed
        elif side is OrderSide.SELL:
            execution_price = reference_price * (1.0 - fraction) - fixed
        else:
            raise ExecutionError(f"unsupported order side: {side!r}")
        if not math.isfinite(execution_price) or execution_price <= 0:
            raise ExecutionError(
                f"adverse price adjustment produced non-positive price {execution_price} "
                f"from reference {reference_price}"
            )
        return execution_price


def build_commission_model(config: CommissionConfig) -> CommissionModel:
    if config.model == "none":
        return NoCommission()
    if config.model == "fixed":
        return FixedCommission(config.fixed_amount)
    if config.model == "percent":
        return PercentCommission(config.rate, config.minimum)
    raise ConfigurationError(f"unsupported commission model: {config.model!r}")


def build_price_adjustment_model(
    slippage: SlippageConfig,
    spread: SpreadConfig,
) -> PriceAdjustmentModel:
    return PriceAdjustmentModel(
        slippage_bps=slippage.bps,
        slippage_per_share=slippage.per_share,
        half_spread_bps=spread.half_spread_bps,
    )
