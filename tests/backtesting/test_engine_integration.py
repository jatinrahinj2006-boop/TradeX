from __future__ import annotations

import json
from datetime import datetime

import pandas as pd
import pytest

from backtesting import (
    BacktestConfig,
    BacktestStatus,
    CommissionConfig,
    DataValidationError,
    GapPolicy,
    Signal,
    SignalAction,
    SlippageConfig,
    StrategyError,
    run_backtest,
)
from backtesting.strategy import SmaCrossoverConfig, SmaCrossoverStrategy
from tests.backtesting.conftest import make_ohlcv


class ScriptedStrategy:
    """Deterministic test strategy emitting actions on configured bar indices."""

    strategy_id = "scripted"

    def __init__(self, actions):
        self._actions = dict(actions)
        self._started = 0
        self._finished = 0

    def on_start(self):
        self._started += 1

    def on_finish(self):
        self._finished += 1

    def on_bar(self, context):
        action = self._actions.get(context.bar_index)
        if action is None:
            return ()
        if isinstance(action, tuple):
            signal_action, quantity = action
        else:
            signal_action, quantity = action, None
        return (
            Signal(
                symbol=context.symbol,
                action=signal_action,
                timestamp=context.timestamp,
                bar_index=context.bar_index,
                quantity=quantity,
                reason="scripted",
            ),
        )


class NoOpStrategy:
    strategy_id = "noop"

    def on_start(self):
        pass

    def on_bar(self, context):
        return ()

    def on_finish(self):
        pass


def _manual_frame():
    return make_ohlcv(
        closes=[102, 107, 112, 111, 108],
        opens=[100, 103, 110, 113, 105],
        highs=[105, 108, 115, 116, 110],
        lows=[99, 102, 108, 109, 103],
    )


def test_engine_manual_example_exact_accounting():
    config = BacktestConfig(
        initial_capital=10000.0,
        commission=CommissionConfig(model="fixed", fixed_amount=5.0),
        slippage=SlippageConfig(per_share=0.5),
        periods_per_year=252.0,
    )
    strategy = ScriptedStrategy(
        {
            1: (SignalAction.BUY, 10.0),
            3: (SignalAction.SELL, None),
        }
    )
    result = run_backtest(_manual_frame(), strategy, config, symbol="TEST")

    assert result.status is BacktestStatus.COMPLETED
    assert result.warnings == ()
    assert strategy._started == 1 and strategy._finished == 1
    assert len(result.orders) == 2
    assert len(result.executions) == 2
    assert len(result.trades) == 1

    buy_order, sell_order = result.orders
    assert buy_order.side.value == "buy"
    assert buy_order.signal_bar_index == 1
    assert buy_order.eligible_bar_index == 2
    assert buy_order.status.value == "filled"
    assert sell_order.side.value == "sell"
    assert sell_order.signal_bar_index == 3
    assert sell_order.eligible_bar_index == 4
    assert sell_order.status.value == "filled"

    buy_exec, sell_exec = result.executions
    assert buy_exec.bar_index == 2
    assert buy_exec.reference_price == pytest.approx(110.0)
    assert buy_exec.execution_price == pytest.approx(110.5)
    assert buy_exec.commission == pytest.approx(5.0)
    assert buy_exec.notional == pytest.approx(1105.0)
    assert buy_exec.slippage_cost == pytest.approx(5.0)
    assert sell_exec.bar_index == 4
    assert sell_exec.reference_price == pytest.approx(105.0)
    assert sell_exec.execution_price == pytest.approx(104.5)
    assert sell_exec.commission == pytest.approx(5.0)
    assert sell_exec.notional == pytest.approx(1045.0)
    assert sell_exec.slippage_cost == pytest.approx(5.0)

    trade = result.trades[0]
    assert trade.quantity == 10.0
    assert trade.entry_price == pytest.approx(110.5)
    assert trade.exit_price == pytest.approx(104.5)
    assert trade.entry_bar_index == 2
    assert trade.exit_bar_index == 4
    assert trade.gross_pnl == pytest.approx(-60.0)
    assert trade.entry_commission == pytest.approx(5.0)
    assert trade.exit_commission == pytest.approx(5.0)
    assert trade.total_commissions == pytest.approx(10.0)
    assert trade.slippage_cost == pytest.approx(10.0)
    assert trade.net_pnl == pytest.approx(-70.0)

    cash_path = [point.cash for point in result.equity_curve]
    equity_path = [point.equity for point in result.equity_curve]
    assert cash_path == pytest.approx([10000.0, 10000.0, 8890.0, 8890.0, 9930.0])
    assert equity_path == pytest.approx([10000.0, 10000.0, 10010.0, 10000.0, 9930.0])

    assert result.final_equity == pytest.approx(9930.0)
    assert result.total_return == pytest.approx(-0.007)
    assert result.total_fees == pytest.approx(10.0)
    assert result.total_slippage == pytest.approx(10.0)
    assert result.metrics.trade_count == 1
    assert result.metrics.win_rate == pytest.approx(0.0)
    assert result.metrics.profit_factor == pytest.approx(0.0)
    assert result.metrics.max_drawdown == pytest.approx(9930.0 / 10010.0 - 1.0)
    assert result.open_positions == ()


def test_sma_crossover_integration_executes_next_bar_open():
    closes = [10, 9, 8, 7, 9, 11, 12, 13, 10, 8]
    data = make_ohlcv(closes)
    config = BacktestConfig(initial_capital=10000.0)
    strategy = SmaCrossoverStrategy(SmaCrossoverConfig(fast_window=2, slow_window=3, trade_size=10))
    result = run_backtest(data, strategy, config, symbol="TEST")

    assert [order.signal_bar_index for order in result.orders] == [5, 8]
    assert [order.eligible_bar_index for order in result.orders] == [6, 9]
    assert [execution.bar_index for execution in result.executions] == [6, 9]
    assert result.executions[0].reference_price == pytest.approx(data.loc[6, "open"])
    assert result.executions[1].reference_price == pytest.approx(data.loc[9, "open"])
    assert result.warnings == ()
    assert result.status is BacktestStatus.COMPLETED


def test_last_bar_signal_expires_without_execution():
    data = make_ohlcv([100.0])
    config = BacktestConfig(initial_capital=10000.0)
    strategy = ScriptedStrategy({0: (SignalAction.BUY, 5.0)})
    result = run_backtest(data, strategy, config, symbol="TEST")

    assert len(result.executions) == 0
    assert len(result.orders) == 1
    assert result.orders[0].status.value == "expired"
    assert any(w.code == "PENDING_ORDERS_EXPIRED" for w in result.warnings)
    assert result.final_equity == 10000.0


def test_insufficient_cash_rejects_order_without_accounting_change():
    data = make_ohlcv(
        closes=[100.0, 2000.0],
        opens=[100.0, 2000.0],
        highs=[101.0, 2001.0],
        lows=[99.0, 1999.0],
    )
    config = BacktestConfig(initial_capital=1000.0)
    strategy = ScriptedStrategy({0: (SignalAction.BUY, 10.0)})
    result = run_backtest(data, strategy, config, symbol="TEST")

    assert len(result.executions) == 0
    assert result.orders[0].status.value == "rejected"
    assert result.orders[0].rejection_reason == "insufficient_cash"
    assert any(
        w.code == "ORDER_REJECTED" and w.context["reason"] == "insufficient_cash"
        for w in result.warnings
    )
    assert result.final_equity == pytest.approx(1000.0)
    assert result.total_fees == 0.0
    assert result.total_slippage == 0.0


def test_sell_without_position_is_rejected_with_warning():
    data = make_ohlcv([100.0, 101.0])
    strategy = ScriptedStrategy({0: (SignalAction.SELL, 1.0)})
    result = run_backtest(data, strategy, BacktestConfig(initial_capital=1000.0), symbol="TEST")
    assert result.orders[0].status.value == "rejected"
    assert result.orders[0].rejection_reason == "no_open_position_to_sell"
    assert any(w.code == "ORDER_REJECTED" for w in result.warnings)


def test_unclosed_position_marked_to_market_and_warned():
    data = make_ohlcv(
        closes=[100.0, 110.0, 110.0],
        opens=[100.0, 100.0, 105.0],
        highs=[101.0, 111.0, 111.0],
        lows=[99.0, 99.0, 104.0],
    )
    strategy = ScriptedStrategy({0: (SignalAction.BUY, 10.0)})
    result = run_backtest(data, strategy, BacktestConfig(initial_capital=10000.0), symbol="TEST")

    assert len(result.executions) == 1
    assert result.final_equity == pytest.approx(10000.0 - 1000.0 + 1100.0)
    assert len(result.open_positions) == 1
    assert result.open_positions[0].quantity == 10.0
    assert result.open_positions[0].unrealized_gross_pnl == pytest.approx(100.0)
    assert any(w.code == "UNCLOSED_POSITION" for w in result.warnings)
    assert result.metrics.trade_count == 0


def test_gap_warning_and_raise_policy_in_engine():
    data = make_ohlcv([100.0, 101.0, 102.0, 103.0])
    data.loc[3, "timestamp"] = data.loc[2, "timestamp"] + pd.Timedelta(days=3)
    strategy = NoOpStrategy()
    result = run_backtest(
        data,
        strategy,
        BacktestConfig(initial_capital=1000.0, gap_policy=GapPolicy.WARN),
        symbol="TEST",
    )
    assert any(w.code == "DATA_GAP" for w in result.warnings)
    assert result.data_snapshot.gaps[0].missing_intervals == 2

    with pytest.raises(DataValidationError):
        run_backtest(
            data,
            NoOpStrategy(),
            BacktestConfig(initial_capital=1000.0, gap_policy=GapPolicy.RAISE),
            symbol="TEST",
        )


def test_deterministic_results_and_serialization():
    data = make_ohlcv([10, 9, 8, 7, 9, 11, 12, 13, 10, 8])
    config = BacktestConfig(initial_capital=10000.0)
    first = run_backtest(
        data,
        SmaCrossoverStrategy(SmaCrossoverConfig(fast_window=2, slow_window=3, trade_size=10)),
        config,
        symbol="TEST",
    )
    second = run_backtest(
        data,
        SmaCrossoverStrategy(SmaCrossoverConfig(fast_window=2, slow_window=3, trade_size=10)),
        config,
        symbol="TEST",
    )
    assert first.run_id == second.run_id
    assert first.to_dict() == second.to_dict()
    assert json.dumps(first.to_dict())

    different = run_backtest(
        data,
        SmaCrossoverStrategy(SmaCrossoverConfig(fast_window=2, slow_window=3, trade_size=11)),
        config,
        symbol="TEST",
    )
    assert different.run_id != first.run_id


def test_strategy_contract_violations_raise():
    class WrongBarStrategy(NoOpStrategy):
        def on_bar(self, context):
            return (
                Signal(
                    symbol=context.symbol,
                    action=SignalAction.BUY,
                    timestamp=context.timestamp,
                    bar_index=context.bar_index + 1,
                    quantity=1.0,
                ),
            )

    with pytest.raises(StrategyError):
        run_backtest(
            make_ohlcv([100.0, 101.0]),
            WrongBarStrategy(),
            BacktestConfig(initial_capital=1000.0),
            symbol="TEST",
        )


def test_result_contract_contains_required_fields_and_assumptions():
    result = run_backtest(
        make_ohlcv([100.0, 101.0]),
        NoOpStrategy(),
        BacktestConfig(
            initial_capital=1000.0,
            commission=CommissionConfig(model="percent", rate=0.001),
            slippage=SlippageConfig(bps=5.0),
        ),
        symbol="TEST",
    )
    payload = result.to_dict()
    for key in (
        "run_id",
        "strategy_id",
        "initial_capital",
        "final_equity",
        "equity_curve",
        "trades",
        "orders",
        "executions",
        "total_return",
        "total_fees",
        "total_slippage",
        "assumptions",
        "warnings",
        "status",
    ):
        assert key in payload
    assert payload["assumptions"]["execution_model"] == "next_bar_open_market"
    assert payload["assumptions"]["commission"]["rate"] == 0.001
    assert payload["assumptions"]["data_sha256"] == result.data_snapshot.sha256
