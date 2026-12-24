from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backtesting.exceptions import AccountingError
from backtesting.models import ExecutionRecord, OrderSide
from backtesting.portfolio import PortfolioAccounting

START = datetime(2024, 1, 1, tzinfo=timezone.utc)


def _execution(
    side,
    quantity,
    price,
    *,
    commission=0.0,
    slippage_cost=0.0,
    bar_index=0,
    execution_id=None,
    symbol="TEST",
):
    execution_id = execution_id or f"EXEC-{bar_index:06d}"
    return ExecutionRecord(
        execution_id=execution_id,
        order_id=f"ORD-{bar_index:06d}",
        symbol=symbol,
        side=side,
        timestamp=START + timedelta(days=bar_index),
        bar_index=bar_index,
        quantity=quantity,
        reference_price=price,
        execution_price=price,
        slippage_per_share=(slippage_cost / quantity) if quantity else 0.0,
        notional=quantity * price,
        commission=commission,
        slippage_cost=slippage_cost,
    )


def test_buy_updates_cash_position_and_unrealized_pnl():
    portfolio = PortfolioAccounting(10000.0)
    trade = portfolio.apply_fill(
        _execution(OrderSide.BUY, 10.0, 100.0, commission=5.0, slippage_cost=10.0, bar_index=1)
    )
    assert trade is None
    assert portfolio.cash == pytest.approx(8995.0)
    assert portfolio.quantity("TEST") == 10.0
    assert portfolio.total_commissions == 5.0
    assert portfolio.total_slippage == 10.0

    valuation = portfolio.valuation({"TEST": 110.0})
    assert valuation.market_value == pytest.approx(1100.0)
    assert valuation.equity == pytest.approx(10095.0)
    position = valuation.positions[0]
    assert position.average_entry_price == 100.0
    assert position.unrealized_gross_pnl == pytest.approx(100.0)
    assert position.unrealized_net_pnl == pytest.approx(95.0)
    assert position.entry_commissions_remaining == 5.0


def test_partial_sell_realized_pnl_and_commission_allocation():
    portfolio = PortfolioAccounting(10000.0)
    portfolio.apply_fill(
        _execution(OrderSide.BUY, 10.0, 100.0, commission=5.0, slippage_cost=10.0, bar_index=1)
    )
    trade = portfolio.apply_fill(
        _execution(OrderSide.SELL, 4.0, 120.0, commission=2.0, slippage_cost=2.0, bar_index=2)
    )
    assert trade is not None
    assert trade.quantity == 4.0
    assert trade.gross_pnl == pytest.approx(80.0)
    assert trade.entry_commission == pytest.approx(2.0)
    assert trade.exit_commission == pytest.approx(2.0)
    assert trade.total_commissions == pytest.approx(4.0)
    assert trade.slippage_cost == pytest.approx(6.0)  # 4 + 2
    assert trade.net_pnl == pytest.approx(76.0)
    assert portfolio.cash == pytest.approx(9473.0)
    assert portfolio.quantity("TEST") == 6.0
    assert portfolio.realized_pnl_gross == pytest.approx(80.0)
    assert portfolio.realized_pnl_net == pytest.approx(76.0)

    valuation = portfolio.valuation({"TEST": 120.0})
    position = valuation.positions[0]
    assert position.average_entry_price == 100.0
    assert position.unrealized_gross_pnl == pytest.approx(120.0)
    assert position.unrealized_net_pnl == pytest.approx(117.0)
    assert position.entry_commissions_remaining == pytest.approx(3.0)


def test_full_close_zeroes_position_and_reports_loss():
    portfolio = PortfolioAccounting(10000.0)
    portfolio.apply_fill(
        _execution(OrderSide.BUY, 10.0, 100.0, commission=5.0, slippage_cost=0.0, bar_index=1)
    )
    portfolio.apply_fill(
        _execution(OrderSide.SELL, 4.0, 120.0, commission=2.0, slippage_cost=0.0, bar_index=2)
    )
    trade = portfolio.apply_fill(
        _execution(OrderSide.SELL, 6.0, 90.0, commission=2.0, slippage_cost=0.0, bar_index=3)
    )
    assert trade is not None
    assert trade.gross_pnl == pytest.approx(-60.0)
    assert trade.entry_commission == pytest.approx(3.0)
    assert trade.exit_commission == pytest.approx(2.0)
    assert trade.net_pnl == pytest.approx(-65.0)
    assert portfolio.quantity("TEST") == 0.0
    assert portfolio.cash == pytest.approx(10011.0)
    assert portfolio.total_commissions == pytest.approx(9.0)
    assert portfolio.valuation({"TEST": 90.0}).positions == ()
    assert len(portfolio.trades) == 2


def test_weighted_average_entry_price_across_multiple_buys():
    portfolio = PortfolioAccounting(10000.0)
    portfolio.apply_fill(_execution(OrderSide.BUY, 10.0, 100.0, commission=5.0, bar_index=1))
    portfolio.apply_fill(_execution(OrderSide.BUY, 5.0, 130.0, commission=3.0, bar_index=2))
    assert portfolio.quantity("TEST") == 15.0
    trade = portfolio.apply_fill(
        _execution(OrderSide.SELL, 15.0, 140.0, commission=4.0, bar_index=3)
    )
    assert trade is not None
    assert trade.entry_price == pytest.approx((10 * 100 + 5 * 130) / 15)
    assert trade.gross_pnl == pytest.approx(450.0)
    assert trade.entry_commission == pytest.approx(8.0)
    assert trade.net_pnl == pytest.approx(438.0)
    assert portfolio.total_commissions == pytest.approx(12.0)
    assert portfolio.cash == pytest.approx(10000 - 1000 - 5 - 650 - 3 + 2100 - 4)


def test_insufficient_cash_raises_and_does_not_mutate_state():
    portfolio = PortfolioAccounting(100.0)
    with pytest.raises(AccountingError):
        portfolio.apply_fill(_execution(OrderSide.BUY, 2.0, 100.0, commission=1.0))
    assert portfolio.cash == 100.0
    assert portfolio.quantity("TEST") == 0.0
    assert portfolio.total_commissions == 0.0


def test_sell_without_position_or_excess_quantity_raises():
    portfolio = PortfolioAccounting(1000.0)
    with pytest.raises(AccountingError):
        portfolio.apply_fill(_execution(OrderSide.SELL, 1.0, 100.0))
    portfolio.apply_fill(_execution(OrderSide.BUY, 2.0, 100.0, bar_index=1))
    with pytest.raises(AccountingError):
        portfolio.apply_fill(_execution(OrderSide.SELL, 3.0, 100.0, bar_index=2))
    assert portfolio.quantity("TEST") == 2.0


def test_invalid_execution_values_raise():
    portfolio = PortfolioAccounting(1000.0)
    with pytest.raises(AccountingError):
        portfolio.apply_fill(_execution(OrderSide.BUY, 0.0, 100.0))
    with pytest.raises(AccountingError):
        portfolio.apply_fill(_execution(OrderSide.BUY, 1.0, 0.0))
    with pytest.raises(AccountingError):
        portfolio.apply_fill(_execution(OrderSide.BUY, 1.0, 100.0, commission=-1.0))


def test_valuation_missing_mark_price_raises():
    portfolio = PortfolioAccounting(1000.0)
    portfolio.apply_fill(_execution(OrderSide.BUY, 2.0, 100.0, bar_index=1))
    with pytest.raises(AccountingError):
        portfolio.valuation({})
    with pytest.raises(AccountingError):
        portfolio.valuation({"TEST": 0.0})
