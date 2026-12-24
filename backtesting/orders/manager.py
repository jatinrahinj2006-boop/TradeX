"""Deterministic order management system."""

from __future__ import annotations

import math
from datetime import datetime

from ..exceptions import OrderValidationError
from ..models import (
    ExecutionRecord,
    OrderRecord,
    OrderSide,
    OrderStatus,
    OrderType,
    Signal,
    SignalAction,
)
from ..portfolio.models import PortfolioView
from .models import Order


class OrderManager:
    """Convert signals to orders and maintain deterministic order lifecycles."""

    def __init__(
        self,
        max_open_orders_per_symbol: int = 1,
        tolerance: float | None = None,
        *,
        quantity_tolerance: float | None = None,
    ) -> None:
        if (
            not isinstance(max_open_orders_per_symbol, int)
            or isinstance(max_open_orders_per_symbol, bool)
            or max_open_orders_per_symbol < 1
        ):
            raise OrderValidationError("max_open_orders_per_symbol must be an integer >= 1")
        if tolerance is not None and quantity_tolerance is not None:
            raise OrderValidationError(
                "supply only quantity_tolerance; tolerance is a legacy alias"
            )
        effective_tolerance = (
            quantity_tolerance if quantity_tolerance is not None else tolerance
        )
        if effective_tolerance is None:
            effective_tolerance = 1e-9
        if not math.isfinite(float(effective_tolerance)) or effective_tolerance < 0:
            raise OrderValidationError("quantity_tolerance must be finite and non-negative")
        self._max_open_orders_per_symbol = max_open_orders_per_symbol
        self._quantity_tolerance = float(effective_tolerance)
        self._orders: list[Order] = []
        self._next_order_number = 1

    @property
    def max_open_orders_per_symbol(self) -> int:
        return self._max_open_orders_per_symbol

    def _next_order_id(self) -> str:
        order_id = f"ORD-{self._next_order_number:06d}"
        self._next_order_number += 1
        return order_id

    def _pending_count(self, symbol: str) -> int:
        return sum(
            1
            for order in self._orders
            if order.symbol == symbol and order.status is OrderStatus.PENDING
        )

    def _reject(
        self,
        *,
        order_id: str,
        signal: Signal,
        side: OrderSide,
        quantity: float,
        created_at: datetime,
        eligible_bar_index: int,
        reason: str,
    ) -> Order:
        order = Order(
            order_id=order_id,
            symbol=signal.symbol,
            side=side,
            order_type=OrderType.MARKET,
            quantity=quantity if math.isfinite(quantity) else 0.0,
            created_at=created_at,
            submitted_at=None,
            signal_bar_index=signal.bar_index,
            eligible_bar_index=eligible_bar_index,
            status=OrderStatus.REJECTED,
            signal_reason=signal.reason,
            rejection_reason=reason,
        )
        self._orders.append(order)
        return order

    def submit_signal(
        self,
        signal: Signal,
        *,
        current_bar_index: int,
        timestamp: datetime,
        portfolio_view: PortfolioView,
        symbol: str | None = None,
    ) -> Order | None:
        """Convert a signal into a pending order or a rejected order record.

        HOLD signals produce no order and return ``None``. The order is assigned
        eligibility at ``current_bar_index + 1`` so it cannot execute on the bar
        whose close produced the signal.
        """

        if not isinstance(signal.action, SignalAction):
            raise OrderValidationError(f"unsupported signal action: {signal.action!r}")
        if signal.action is SignalAction.HOLD:
            return None
        if symbol is not None and signal.symbol != symbol:
            raise OrderValidationError(
                f"signal symbol {signal.symbol!r} does not match active symbol {symbol!r}"
            )
        if signal.bar_index != current_bar_index:
            raise OrderValidationError(
                f"signal bar_index {signal.bar_index} does not match current bar {current_bar_index}"
            )

        side = OrderSide.BUY if signal.action is SignalAction.BUY else OrderSide.SELL
        order_id = self._next_order_id()
        eligible_bar_index = current_bar_index + 1
        position_quantity = float(portfolio_view.quantities.get(signal.symbol, 0.0))

        quantity: float
        rejection_reason: str | None = None

        if signal.quantity is None:
            if side is OrderSide.SELL:
                quantity = position_quantity
                if position_quantity <= 0:
                    rejection_reason = "no_open_position_to_sell"
            else:
                quantity = 0.0
                rejection_reason = "missing_buy_quantity"
        else:
            try:
                quantity = float(signal.quantity)
            except (TypeError, ValueError):
                quantity = 0.0
                rejection_reason = "invalid_order_quantity"

        if rejection_reason is None:
            if not math.isfinite(quantity) or quantity <= 0:
                rejection_reason = "invalid_order_quantity"

        if rejection_reason is None and side is OrderSide.SELL:
            if position_quantity <= 0:
                rejection_reason = "no_open_position_to_sell"
            elif quantity > position_quantity + self._quantity_tolerance:
                rejection_reason = "sell_quantity_exceeds_position"

        if rejection_reason is None and self._pending_count(signal.symbol) >= (
            self._max_open_orders_per_symbol
        ):
            rejection_reason = "duplicate_pending_order"

        if rejection_reason is not None:
            return self._reject(
                order_id=order_id,
                signal=signal,
                side=side,
                quantity=quantity,
                created_at=timestamp,
                eligible_bar_index=eligible_bar_index,
                reason=rejection_reason,
            )

        if side is OrderSide.SELL:
            # Clip tiny floating-point overshoot inside quantity_tolerance so
            # the order can never request more shares than are held.
            quantity = min(quantity, position_quantity)

        order = Order(
            order_id=order_id,
            symbol=signal.symbol,
            side=side,
            order_type=OrderType.MARKET,
            quantity=quantity,
            created_at=timestamp,
            submitted_at=timestamp,
            signal_bar_index=signal.bar_index,
            eligible_bar_index=eligible_bar_index,
            status=OrderStatus.PENDING,
            signal_reason=signal.reason,
        )
        self._orders.append(order)
        return order

    def eligible_pending(self, bar_index: int) -> tuple[Order, ...]:
        """Return pending orders eligible for execution at ``bar_index``."""

        return tuple(
            order
            for order in self._orders
            if order.status is OrderStatus.PENDING and order.eligible_bar_index <= bar_index
        )

    def mark_filled(self, order: Order, execution: ExecutionRecord) -> None:
        """Mark a pending order as fully filled."""

        if order not in self._orders:
            raise OrderValidationError("cannot fill an order unknown to this manager")
        if order.status is not OrderStatus.PENDING:
            raise OrderValidationError(
                f"cannot fill order {order.order_id} in status {order.status.value}"
            )
        if not math.isclose(
            execution.quantity,
            order.quantity,
            rel_tol=0.0,
            abs_tol=max(self._quantity_tolerance, 1e-12),
        ):
            raise OrderValidationError(
                "initial engine supports full fills only; "
                f"order {order.order_id} quantity={order.quantity} execution={execution.quantity}"
            )
        order.status = OrderStatus.FILLED
        order.filled_quantity = execution.quantity
        order.average_fill_price = execution.execution_price
        order.execution_id = execution.execution_id

    def mark_rejected(self, order: Order, reason: str) -> None:
        """Mark a pending order as rejected during execution validation."""

        if order not in self._orders:
            raise OrderValidationError("cannot reject an order unknown to this manager")
        if order.status is not OrderStatus.PENDING:
            raise OrderValidationError(
                f"cannot reject order {order.order_id} in status {order.status.value}"
            )
        order.status = OrderStatus.REJECTED
        order.rejection_reason = reason

    def expire_pending(self) -> tuple[Order, ...]:
        """Expire all still-pending orders at end of data."""

        expired = [order for order in self._orders if order.status is OrderStatus.PENDING]
        for order in expired:
            order.status = OrderStatus.EXPIRED
        return tuple(expired)

    def order_records(self) -> tuple[OrderRecord, ...]:
        return tuple(order.to_record() for order in self._orders)

    def all_orders(self) -> tuple[Order, ...]:
        """Return internal orders for engine inspection."""

        return tuple(self._orders)
