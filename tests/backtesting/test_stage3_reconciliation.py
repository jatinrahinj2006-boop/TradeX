from __future__ import annotations

import math

import pytest

from backtesting import (
    BacktestConfig,
    CommissionConfig,
    Signal,
    SignalAction,
    SlippageConfig,
    SpreadConfig,
    run_backtest,
    validate_market_data,
)
from backtesting.strategy import SmaCrossoverConfig, SmaCrossoverStrategy
from tests.backtesting.conftest import make_ohlcv


class ScriptedStrategy:
    strategy_id = "reconciliation_scripted"

    def __init__(self, actions):
        self._actions = dict(actions)

    def on_start(self):
        pass

    def on_finish(self):
        pass

    def on_bar(self, context):
        action = self._actions.get(context.bar_index)
        if action is None:
            return ()
        signal_action, quantity = action
        return (
            Signal(
                symbol=context.symbol,
                action=signal_action,
                timestamp=context.timestamp,
                bar_index=context.bar_index,
                quantity=quantity,
                reason="reconcile",
            ),
        )


class MutatingStrategy:
    strategy_id = "mutating"

    def __init__(self):
        self.observed_closes = []

    def on_start(self):
        self.observed_closes = []

    def on_finish(self):
        pass

    def on_bar(self, context):
        self.observed_closes.append(context.close)
        close_history = context.view.history("close")
        close_history[0] = 999_999.0
        private_array = context.view._arrays["close"]
        private_array.setflags(write=True)
        private_array[0] = -123.0
        private_array[-1] = -456.0
        return ()


def _reconciliation_frame():
    return make_ohlcv(
        closes=[100.0, 102.0, 104.0, 103.0, 101.0, 105.0, 108.0, 106.0],
        opens=[100.0, 101.0, 103.0, 105.0, 102.0, 100.0, 106.0, 109.0],
    )


def test_engine_accounting_reconciles_to_executions_trades_and_positions():
    config = BacktestConfig(
        initial_capital=10_000.0,
        commission=CommissionConfig(model="fixed", fixed_amount=2.0),
        slippage=SlippageConfig(per_share=0.25),
        spread=SpreadConfig(half_spread_bps=10.0),
        periods_per_year=252.0,
    )
    result = run_backtest(
        _reconciliation_frame(),
        ScriptedStrategy(
            {
                1: (SignalAction.BUY, 10.0),
                3: (SignalAction.SELL, 4.0),
                5: (SignalAction.BUY, 2.0),
            }
        ),
        config,
        symbol="TEST",
    )

    # Order-to-execution lifecycle reconciliation.
    executions_by_order = {execution.order_id: execution for execution in result.executions}
    assert len(executions_by_order) == len(result.executions)
    assert len({execution.execution_id for execution in result.executions}) == len(
        result.executions
    )
    for order in result.orders:
        assert order.eligible_bar_index == order.signal_bar_index + 1
        if order.status.value == "filled":
            execution = executions_by_order[order.order_id]
            assert order.execution_id == execution.execution_id
            assert order.filled_quantity == pytest.approx(execution.quantity)
            assert order.average_fill_price == pytest.approx(execution.execution_price)
            assert execution.bar_index >= order.eligible_bar_index
            assert execution.commission == pytest.approx(2.0)
            assert execution.notional == pytest.approx(
                execution.quantity * execution.execution_price
            )
            assert execution.slippage_cost == pytest.approx(
                execution.quantity * execution.slippage_per_share
            )

    # Cost reconciliation.
    total_fees = sum(execution.commission for execution in result.executions)
    total_slippage = sum(execution.slippage_cost for execution in result.executions)
    assert result.total_fees == pytest.approx(total_fees)
    assert result.total_slippage == pytest.approx(total_slippage)
    assert result.total_costs == pytest.approx(total_fees + total_slippage)

    # Trade reconciliation: partial close and average-cost addition.
    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade.quantity == pytest.approx(4.0)
    assert trade.symbol == "TEST"
    assert trade.gross_pnl == pytest.approx(
        (trade.exit_price - trade.entry_price) * trade.quantity
    )
    assert trade.total_commissions == pytest.approx(
        trade.entry_commission + trade.exit_commission
    )
    assert trade.net_pnl == pytest.approx(trade.gross_pnl - trade.total_commissions)
    assert result.realized_pnl_gross == pytest.approx(sum(t.gross_pnl for t in result.trades))
    assert result.realized_pnl_net == pytest.approx(sum(t.net_pnl for t in result.trades))

    # Cash ledger reconciliation from executions only.
    cash_after_ledger = result.initial_capital
    for execution in result.executions:
        if execution.side.value == "buy":
            cash_after_ledger -= execution.notional + execution.commission
        else:
            cash_after_ledger += execution.notional - execution.commission
    assert result.equity_curve[-1].cash == pytest.approx(cash_after_ledger)

    # Open position and equity reconciliation.
    assert len(result.open_positions) == 1
    position = result.open_positions[0]
    assert position.symbol == "TEST"
    assert position.quantity == pytest.approx(8.0)
    assert position.market_price == pytest.approx(106.0)
    last_point = result.equity_curve[-1]
    assert result.final_equity == pytest.approx(last_point.equity)
    assert last_point.equity == pytest.approx(last_point.cash + last_point.market_value)
    assert last_point.market_value == pytest.approx(position.market_value)
    assert position.unrealized_net_pnl == pytest.approx(
        (position.market_price - position.average_entry_price) * position.quantity
        - position.entry_commissions_remaining
    )

    # Overall P&L identity: total P&L = realized net + open unrealized net.
    assert result.total_pnl == pytest.approx(result.final_equity - result.initial_capital)
    assert result.total_pnl == pytest.approx(
        result.realized_pnl_net + sum(p.unrealized_net_pnl for p in result.open_positions)
    )

    # Every equity point satisfies accounting identities.
    for point in result.equity_curve:
        assert point.equity == pytest.approx(point.cash + point.market_value)
        assert point.peak_equity >= point.equity or math.isclose(
            point.peak_equity, point.equity, rel_tol=0, abs_tol=1e-12
        )
        assert point.drawdown == pytest.approx(point.equity / point.peak_equity - 1.0)


def test_closed_position_result_has_zero_open_quantity_and_full_cash_reconciliation():
    config = BacktestConfig(
        initial_capital=5000.0,
        commission=CommissionConfig(model="percent", rate=0.001, minimum=1.0),
        slippage=SlippageConfig(bps=5.0),
        periods_per_year=252.0,
    )
    result = run_backtest(
        _reconciliation_frame(),
        ScriptedStrategy(
            {
                1: (SignalAction.BUY, 10.0),
                2: (SignalAction.SELL, None),
                4: (SignalAction.BUY, 5.0),
                5: (SignalAction.SELL, None),
            }
        ),
        config,
        symbol="TEST",
    )
    assert result.open_positions == ()
    assert len(result.trades) == 2
    assert result.total_pnl == pytest.approx(result.realized_pnl_net)
    assert result.final_equity == pytest.approx(result.equity_curve[-1].cash)
    assert result.metrics.trade_count == 2


def test_strategy_private_view_mutation_cannot_corrupt_engine_or_later_bars():
    frame = _reconciliation_frame()
    validated = validate_market_data(frame, "TEST")
    strategy = MutatingStrategy()
    result = run_backtest(
        frame,
        strategy,
        BacktestConfig(initial_capital=1000.0),
        symbol="TEST",
    )
    # Strategy's own history copy was mutated, but engine bar closes and data
    # provenance are untouched.
    assert strategy.observed_closes == [100.0, 102.0, 104.0, 103.0, 101.0, 105.0, 108.0, 106.0]
    assert result.data_snapshot.sha256 == validated.snapshot.sha256
    assert [point.market_value for point in result.equity_curve] == [0.0] * len(frame)
    assert [point.equity for point in result.equity_curve] == [1000.0] * len(frame)


def test_sma_crossover_repeated_runs_are_identical_and_state_is_isolated():
    data = make_ohlcv([100.0, 101.0, 103.0, 105.0, 104.0, 102.0, 100.0, 99.0, 101.0, 104.0])
    config = BacktestConfig(initial_capital=10_000.0, periods_per_year=252.0)
    strategy_config = SmaCrossoverConfig(fast_window=2, slow_window=3, trade_size=10.0)
    first = run_backtest(data, SmaCrossoverStrategy(strategy_config), config, symbol="TEST")
    second = run_backtest(data, SmaCrossoverStrategy(strategy_config), config, symbol="TEST")
    assert first.run_id == second.run_id
    assert first.to_dict() == second.to_dict()

    # A strategy instance reused after a run resets state in on_start and
    # reproduces the same result when given a fresh accounting engine.
    reused = SmaCrossoverStrategy(strategy_config)
    third = run_backtest(data, reused, config, symbol="TEST")
    fourth = run_backtest(data, reused, config, symbol="TEST")
    assert third.to_dict() == fourth.to_dict() == first.to_dict()
