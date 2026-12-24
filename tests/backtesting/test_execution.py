from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backtesting.config import CommissionConfig, SlippageConfig, SpreadConfig
from backtesting.exceptions import ConfigurationError, ExecutionError
from backtesting.execution import (
    ExecutionSimulator,
    FixedCommission,
    NoCommission,
    PercentCommission,
    PriceAdjustmentModel,
    build_commission_model,
    build_price_adjustment_model,
)
from backtesting.models import Bar, OrderSide, OrderStatus, Signal, SignalAction
from backtesting.orders import OrderManager
from backtesting.portfolio.models import PortfolioView

TS = datetime(2024, 1, 2, tzinfo=timezone.utc)


def _bar(index=1, open_price=100.0):
    return Bar(
        index=index,
        timestamp=TS,
        open=open_price,
        high=open_price + 5,
        low=open_price - 5,
        close=open_price + 1,
        volume=1000.0,
    )


def _pending_order(manager, action=SignalAction.BUY, quantity=10.0, bar_index=0, position=0.0):
    signal = Signal(
        symbol="TEST",
        action=action,
        timestamp=TS,
        bar_index=bar_index,
        quantity=quantity,
        reason="test",
    )
    order = manager.submit_signal(
        signal,
        current_bar_index=bar_index,
        timestamp=TS,
        portfolio_view=PortfolioView(cash=100000.0, quantities={"TEST": position} if position else {}),
        symbol="TEST",
    )
    assert order.status is OrderStatus.PENDING
    return order


def test_buy_and_sell_slippage_is_adverse():
    model = PriceAdjustmentModel(slippage_bps=10.0, slippage_per_share=0.25, half_spread_bps=5.0)
    buy_price = model.adjust(100.0, side=OrderSide.BUY)
    sell_price = model.adjust(100.0, side=OrderSide.SELL)
    # 15 bps total = 0.15, plus 0.25 fixed
    assert buy_price == pytest.approx(100.40)
    assert sell_price == pytest.approx(99.60)
    assert buy_price > 100.0
    assert sell_price < 100.0


def test_adjustment_rejects_non_positive_sell_price():
    model = PriceAdjustmentModel(slippage_per_share=10.0)
    with pytest.raises(ExecutionError):
        model.adjust(5.0, side=OrderSide.SELL)


def test_commission_models():
    assert NoCommission().calculate(10, 100) == 0.0
    assert FixedCommission(2.5).calculate(10, 100) == 2.5
    assert PercentCommission(0.001).calculate(10, 100) == pytest.approx(1.0)
    assert PercentCommission(0.001, minimum=2.0).calculate(10, 100) == 2.0
    assert isinstance(build_commission_model(CommissionConfig(model="none")), NoCommission)
    assert isinstance(
        build_commission_model(CommissionConfig(model="fixed", fixed_amount=1.0)),
        FixedCommission,
    )
    assert isinstance(
        build_commission_model(CommissionConfig(model="percent", rate=0.001)),
        PercentCommission,
    )
    with pytest.raises(ConfigurationError):
        CommissionConfig(model="percent", rate=0.0)


def test_next_bar_open_buy_execution_cost_calculation():
    manager = OrderManager()
    order = _pending_order(manager, SignalAction.BUY, quantity=10.0)
    simulator = ExecutionSimulator(
        commission_model=FixedCommission(3.0),
        price_adjustment_model=PriceAdjustmentModel(slippage_per_share=0.5),
    )
    outcome = simulator.simulate(order, _bar(index=1, open_price=100.0), PortfolioView(10000.0, {}))
    assert outcome.accepted and outcome.execution is not None
    execution = outcome.execution
    assert execution.execution_id == "EXEC-000001"
    assert execution.order_id == order.order_id
    assert execution.bar_index == 1
    assert execution.reference_price == 100.0
    assert execution.execution_price == 100.5
    assert execution.slippage_per_share == 0.5
    assert execution.slippage_cost == 5.0
    assert execution.notional == 1005.0
    assert execution.commission == 3.0


def test_sell_execution_price_is_lower_than_open():
    manager = OrderManager()
    order = _pending_order(manager, SignalAction.SELL, quantity=5.0, position=5.0)
    simulator = ExecutionSimulator(
        commission_model=PercentCommission(0.01),
        price_adjustment_model=PriceAdjustmentModel(slippage_bps=100.0),  # 1%
    )
    outcome = simulator.simulate(order, _bar(index=1, open_price=100.0), PortfolioView(0.0, {"TEST": 5.0}))
    execution = outcome.execution
    assert execution is not None
    assert execution.execution_price == pytest.approx(99.0)
    assert execution.commission == pytest.approx(5.0 * 99.0 * 0.01)
    assert execution.slippage_cost == pytest.approx(5.0)


def test_execution_rejections():
    manager = OrderManager()
    simulator = ExecutionSimulator(NoCommission(), PriceAdjustmentModel())
    order = _pending_order(manager, SignalAction.BUY, quantity=10.0)

    not_eligible = simulator.simulate(order, _bar(index=0, open_price=100.0), PortfolioView(10000, {}))
    assert not_eligible.rejection_reason == "order_not_yet_eligible"

    insufficient_cash = simulator.simulate(
        order, _bar(index=1, open_price=100.0), PortfolioView(500.0, {})
    )
    assert insufficient_cash.rejection_reason == "insufficient_cash"

    sell_manager = OrderManager()
    sell = _pending_order(
        sell_manager, SignalAction.SELL, quantity=10.0, bar_index=1, position=10.0
    )
    insufficient_position = simulator.simulate(
        sell, _bar(index=2, open_price=100.0), PortfolioView(0.0, {"TEST": 5.0})
    )
    assert insufficient_position.rejection_reason == "insufficient_position"


def test_build_price_adjustment_from_config():
    model = build_price_adjustment_model(
        SlippageConfig(bps=2.0, per_share=0.1),
        SpreadConfig(half_spread_bps=3.0),
    )
    assert model.slippage_bps == 2.0
    assert model.half_spread_bps == 3.0
    assert model.slippage_per_share == 0.1
