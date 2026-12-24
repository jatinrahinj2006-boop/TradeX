"""Deterministic next-bar-open execution simulator."""

from __future__ import annotations

import math
from dataclasses import dataclass

from ..config import BacktestConfig
from ..exceptions import ConfigurationError, ExecutionError
from ..models import Bar, ExecutionRecord, OrderSide, OrderStatus, OrderType
from ..orders.models import Order
from ..portfolio.models import PortfolioView
from .costs import (
    CommissionModel,
    PriceAdjustmentModel,
    build_commission_model,
    build_price_adjustment_model,
)


@dataclass(frozen=True)
class ExecutionOutcome:
    """Result of attempting to execute one pending order."""

    execution: ExecutionRecord | None = None
    rejection_reason: str | None = None

    @property
    def accepted(self) -> bool:
        return self.execution is not None


class ExecutionSimulator:
    """Simulate full fills of market orders at the next eligible bar open."""

    def __init__(
        self,
        commission_model: CommissionModel,
        price_adjustment_model: PriceAdjustmentModel,
        cash_tolerance: float = 1e-9,
        quantity_tolerance: float = 1e-9,
    ) -> None:
        if not math.isfinite(float(cash_tolerance)) or cash_tolerance < 0:
            raise ExecutionError("cash_tolerance must be finite and non-negative")
        if not math.isfinite(float(quantity_tolerance)) or quantity_tolerance < 0:
            raise ExecutionError("quantity_tolerance must be finite and non-negative")
        self._commission_model = commission_model
        self._price_adjustment_model = price_adjustment_model
        self._cash_tolerance = float(cash_tolerance)
        self._quantity_tolerance = float(quantity_tolerance)
        self._next_execution_number = 1

    @classmethod
    def from_config(cls, config: BacktestConfig) -> "ExecutionSimulator":
        return cls(
            commission_model=build_commission_model(config.commission),
            price_adjustment_model=build_price_adjustment_model(
                config.slippage,
                config.spread,
            ),
            cash_tolerance=config.cash_tolerance,
            quantity_tolerance=config.quantity_tolerance,
        )

    def _next_execution_id(self) -> str:
        execution_id = f"EXEC-{self._next_execution_number:06d}"
        self._next_execution_number += 1
        return execution_id

    def simulate(
        self,
        order: Order,
        bar: Bar,
        portfolio_view: PortfolioView,
    ) -> ExecutionOutcome:
        """Return a fill record or a structured rejection reason.

        This method does not mutate portfolio state or order state.
        """

        if order.status is not OrderStatus.PENDING:
            return ExecutionOutcome(rejection_reason="order_not_pending")
        if order.order_type is not OrderType.MARKET:
            return ExecutionOutcome(rejection_reason="unsupported_order_type")
        if order.eligible_bar_index > bar.index:
            return ExecutionOutcome(rejection_reason="order_not_yet_eligible")
        if not math.isfinite(order.quantity) or order.quantity <= 0:
            return ExecutionOutcome(rejection_reason="invalid_order_quantity")

        reference_price = float(bar.open)
        try:
            execution_price = self._price_adjustment_model.adjust(reference_price, order.side)
        except (ExecutionError, ConfigurationError) as exc:  # pragma: no cover - defensive
            return ExecutionOutcome(rejection_reason=str(exc))

        execution_quantity = float(order.quantity)
        if order.side is OrderSide.SELL:
            position_quantity = portfolio_view.quantity(order.symbol)
            if position_quantity <= 0:
                return ExecutionOutcome(rejection_reason="insufficient_position")
            if execution_quantity > position_quantity + self._quantity_tolerance:
                return ExecutionOutcome(rejection_reason="insufficient_position")
            # Clip tiny floating-point overshoot within quantity tolerance.
            execution_quantity = min(execution_quantity, position_quantity)
        elif order.side is not OrderSide.BUY:  # pragma: no cover - enum guards this
            return ExecutionOutcome(rejection_reason="unsupported_order_side")

        try:
            commission = float(
                self._commission_model.calculate(execution_quantity, execution_price)
            )
        except (ExecutionError, ConfigurationError) as exc:  # pragma: no cover - defensive
            return ExecutionOutcome(rejection_reason=str(exc))

        if not math.isfinite(commission) or commission < 0:
            raise ExecutionError(f"commission model returned invalid value {commission!r}")

        notional = execution_quantity * execution_price
        if order.side is OrderSide.BUY:
            required_cash = notional + commission
            if required_cash > portfolio_view.cash + self._cash_tolerance:
                return ExecutionOutcome(rejection_reason="insufficient_cash")
        else:
            resulting_cash = portfolio_view.cash + notional - commission
            if resulting_cash < -self._cash_tolerance:
                return ExecutionOutcome(rejection_reason="insufficient_cash")

        slippage_per_share = abs(execution_price - reference_price)
        slippage_cost = execution_quantity * slippage_per_share
        execution = ExecutionRecord(
            execution_id=self._next_execution_id(),
            order_id=order.order_id,
            symbol=order.symbol,
            side=order.side,
            timestamp=bar.timestamp,
            bar_index=bar.index,
            quantity=execution_quantity,
            reference_price=reference_price,
            execution_price=float(execution_price),
            slippage_per_share=float(slippage_per_share),
            notional=float(notional),
            commission=commission,
            slippage_cost=float(slippage_cost),
        )
        return ExecutionOutcome(execution=execution)
