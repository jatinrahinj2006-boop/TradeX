from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backtesting.exceptions import OrderValidationError
from backtesting.models import (
    ExecutionRecord,
    OrderStatus,
    Signal,
    SignalAction,
)
from backtesting.orders import OrderManager
from backtesting.portfolio.models import PortfolioView

TS = datetime(2024, 1, 2, tzinfo=timezone.utc)


def _signal(action, quantity=None, bar_index=0, symbol="TEST"):
    return Signal(
        symbol=symbol,
        action=action,
        timestamp=TS,
        bar_index=bar_index,
        quantity=quantity,
        reason="test",
    )


def _view(cash=1000.0, qty=0.0, symbol="TEST"):
    return PortfolioView(cash=cash, quantities={symbol: qty} if qty else {})


def _execution(order, execution_id="EXEC-000001", price=100.0):
    return ExecutionRecord(
        execution_id=execution_id,
        order_id=order.order_id,
        symbol=order.symbol,
        side=order.side,
        timestamp=TS,
        bar_index=order.eligible_bar_index,
        quantity=order.quantity,
        reference_price=price,
        execution_price=price,
        slippage_per_share=0.0,
        notional=order.quantity * price,
        commission=0.0,
        slippage_cost=0.0,
    )


def test_buy_signal_creates_next_bar_pending_order():
    manager = OrderManager()
    order = manager.submit_signal(
        _signal(SignalAction.BUY, 5.0),
        current_bar_index=0,
        timestamp=TS,
        portfolio_view=_view(),
        symbol="TEST",
    )
    assert order is not None
    assert order.order_id == "ORD-000001"
    assert order.status is OrderStatus.PENDING
    assert order.eligible_bar_index == 1
    assert order.submitted_at == TS
    assert manager.eligible_pending(0) == ()
    assert manager.eligible_pending(1) == (order,)


def test_hold_signal_produces_no_order():
    manager = OrderManager()
    assert (
        manager.submit_signal(
            _signal(SignalAction.HOLD),
            current_bar_index=0,
            timestamp=TS,
            portfolio_view=_view(),
            symbol="TEST",
        )
        is None
    )
    assert manager.order_records() == ()


def test_buy_without_quantity_is_rejected():
    manager = OrderManager()
    order = manager.submit_signal(
        _signal(SignalAction.BUY),
        current_bar_index=0,
        timestamp=TS,
        portfolio_view=_view(),
        symbol="TEST",
    )
    assert order.status is OrderStatus.REJECTED
    assert order.rejection_reason == "missing_buy_quantity"


@pytest.mark.parametrize("quantity", [0.0, -1.0, float("nan"), float("inf")])
def test_invalid_order_quantity_rejected(quantity):
    manager = OrderManager()
    order = manager.submit_signal(
        _signal(SignalAction.BUY, quantity),
        current_bar_index=0,
        timestamp=TS,
        portfolio_view=_view(),
        symbol="TEST",
    )
    assert order.status is OrderStatus.REJECTED
    assert order.rejection_reason == "invalid_order_quantity"


def test_non_numeric_order_quantity_is_rejected():
    manager = OrderManager()
    order = manager.submit_signal(
        _signal(SignalAction.BUY, "not-a-number"),  # type: ignore[arg-type]
        current_bar_index=0,
        timestamp=TS,
        portfolio_view=_view(),
        symbol="TEST",
    )
    assert order.status is OrderStatus.REJECTED
    assert order.rejection_reason == "invalid_order_quantity"


def test_sell_default_quantity_closes_long_position():
    manager = OrderManager()
    order = manager.submit_signal(
        _signal(SignalAction.SELL),
        current_bar_index=0,
        timestamp=TS,
        portfolio_view=_view(qty=7.5),
        symbol="TEST",
    )
    assert order.status is OrderStatus.PENDING
    assert order.quantity == 7.5


def test_sell_without_position_is_rejected():
    manager = OrderManager()
    order = manager.submit_signal(
        _signal(SignalAction.SELL, 5.0),
        current_bar_index=0,
        timestamp=TS,
        portfolio_view=_view(qty=0.0),
        symbol="TEST",
    )
    assert order.status is OrderStatus.REJECTED
    assert order.rejection_reason == "no_open_position_to_sell"


def test_sell_more_than_position_is_rejected():
    manager = OrderManager()
    order = manager.submit_signal(
        _signal(SignalAction.SELL, 5.0),
        current_bar_index=0,
        timestamp=TS,
        portfolio_view=_view(qty=3.0),
        symbol="TEST",
    )
    assert order.status is OrderStatus.REJECTED
    assert order.rejection_reason == "sell_quantity_exceeds_position"


def test_duplicate_pending_order_is_prevented():
    manager = OrderManager()
    first = manager.submit_signal(
        _signal(SignalAction.BUY, 5.0, bar_index=0),
        current_bar_index=0,
        timestamp=TS,
        portfolio_view=_view(),
        symbol="TEST",
    )
    second = manager.submit_signal(
        _signal(SignalAction.BUY, 5.0, bar_index=1),
        current_bar_index=1,
        timestamp=TS,
        portfolio_view=_view(),
        symbol="TEST",
    )
    assert first.status is OrderStatus.PENDING
    assert second.status is OrderStatus.REJECTED
    assert second.rejection_reason == "duplicate_pending_order"
    assert [record.order_id for record in manager.order_records()] == [
        "ORD-000001",
        "ORD-000002",
    ]


def test_signal_bar_mismatch_raises():
    manager = OrderManager()
    with pytest.raises(OrderValidationError):
        manager.submit_signal(
            _signal(SignalAction.BUY, 5.0, bar_index=2),
            current_bar_index=0,
            timestamp=TS,
            portfolio_view=_view(),
            symbol="TEST",
        )


def test_mark_filled_rejected_fill_and_expire():
    manager = OrderManager()
    order = manager.submit_signal(
        _signal(SignalAction.BUY, 5.0),
        current_bar_index=0,
        timestamp=TS,
        portfolio_view=_view(),
        symbol="TEST",
    )
    execution = _execution(order)
    manager.mark_filled(order, execution)
    assert order.status is OrderStatus.FILLED
    assert order.filled_quantity == 5.0
    assert order.average_fill_price == 100.0
    assert order.execution_id == "EXEC-000001"
    with pytest.raises(OrderValidationError):
        manager.mark_filled(order, execution)

    other = manager.submit_signal(
        _signal(SignalAction.BUY, 5.0, bar_index=1),
        current_bar_index=1,
        timestamp=TS,
        portfolio_view=_view(),
        symbol="TEST",
    )
    expired = manager.expire_pending()
    assert expired == (other,)
    assert other.status is OrderStatus.EXPIRED


def test_mark_filled_requires_full_fill_quantity():
    manager = OrderManager()
    order = manager.submit_signal(
        _signal(SignalAction.BUY, 5.0),
        current_bar_index=0,
        timestamp=TS,
        portfolio_view=_view(),
        symbol="TEST",
    )
    partial = _execution(order)
    partial = ExecutionRecord(**{**partial.__dict__, "quantity": 2.5})
    with pytest.raises(OrderValidationError):
        manager.mark_filled(order, partial)
