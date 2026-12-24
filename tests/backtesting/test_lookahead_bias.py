from __future__ import annotations

import pytest

from backtesting import (
    BacktestConfig,
    LookAheadError,
    Signal,
    SignalAction,
    run_backtest,
)
from tests.backtesting.conftest import make_ohlcv


class ThresholdBuyStrategy:
    strategy_id = "threshold_buy"

    def __init__(self, threshold=100.0, quantity=1.0):
        self.threshold = threshold
        self.quantity = quantity

    def on_start(self):
        pass

    def on_finish(self):
        pass

    def on_bar(self, context):
        if context.position_quantity > 0 or context.close <= self.threshold:
            return ()
        return (
            Signal(
                symbol=context.symbol,
                action=SignalAction.BUY,
                timestamp=context.timestamp,
                bar_index=context.bar_index,
                quantity=self.quantity,
                reason="threshold",
            ),
        )


class ProbeStrategy:
    strategy_id = "probe"

    def __init__(self):
        self.future_access_blocked = False

    def on_start(self):
        pass

    def on_finish(self):
        pass

    def on_bar(self, context):
        try:
            context.view.bar(context.bar_index + 1)
        except LookAheadError:
            self.future_access_blocked = True
        return ()


def test_signal_never_executes_on_signal_bar_open():
    data = make_ohlcv(
        closes=[105.0, 106.0],
        opens=[100.0, 110.0],
        highs=[106.0, 111.0],
        lows=[99.0, 105.0],
    )
    result = run_backtest(
        data,
        ThresholdBuyStrategy(threshold=100.0, quantity=1.0),
        BacktestConfig(initial_capital=1000.0),
        symbol="TEST",
    )
    assert len(result.orders) == 1
    assert result.orders[0].signal_bar_index == 0
    assert result.orders[0].eligible_bar_index == 1
    assert len(result.executions) == 1
    execution = result.executions[0]
    assert execution.bar_index == 1
    assert execution.reference_price == pytest.approx(110.0)
    assert execution.reference_price != pytest.approx(100.0)


def test_single_bar_signal_cannot_execute_same_bar():
    data = make_ohlcv(
        closes=[105.0],
        opens=[100.0],
        highs=[106.0],
        lows=[99.0],
    )
    result = run_backtest(
        data,
        ThresholdBuyStrategy(threshold=100.0, quantity=1.0),
        BacktestConfig(initial_capital=1000.0),
        symbol="TEST",
    )
    assert len(result.executions) == 0
    assert result.orders[0].status.value == "expired"
    assert result.final_equity == pytest.approx(1000.0)


def test_future_bars_cannot_change_earlier_orders_or_executions():
    original = make_ohlcv(
        closes=[105.0, 106.0, 107.0, 108.0, 109.0],
        opens=[100.0, 110.0, 111.0, 112.0, 113.0],
        highs=[106.0, 111.0, 112.0, 113.0, 114.0],
        lows=[99.0, 105.0, 105.0, 106.0, 107.0],
    )
    altered_future = original.copy()
    # Change only bars after bar 3.
    altered_future.loc[4, ["open", "high", "low", "close"]] = [9000.0, 9100.0, 8900.0, 9050.0]

    config = BacktestConfig(initial_capital=1000.0)
    first = run_backtest(
        original,
        ThresholdBuyStrategy(threshold=100.0, quantity=1.0),
        config,
        symbol="TEST",
    )
    second = run_backtest(
        altered_future,
        ThresholdBuyStrategy(threshold=100.0, quantity=1.0),
        config,
        symbol="TEST",
    )

    # Data hash/run_id must differ because the snapshot covers the full dataset.
    assert first.run_id != second.run_id
    # Everything decided before the altered bar is identical.
    assert [o.to_dict() for o in first.orders[:1]] == [o.to_dict() for o in second.orders[:1]]
    assert [e.to_dict() for e in first.executions[:1]] == [e.to_dict() for e in second.executions[:1]]
    assert first.executions[0].bar_index == 1
    assert first.executions[0].reference_price == pytest.approx(110.0)
    assert second.executions[0].reference_price == pytest.approx(110.0)
    for index in range(4):
        assert first.equity_curve[index].equity == pytest.approx(second.equity_curve[index].equity)
    # The final marked equity legitimately changes once the future bar is reached.
    assert first.final_equity != pytest.approx(second.final_equity)


def test_strategy_context_blocks_future_bar_access():
    probe = ProbeStrategy()
    result = run_backtest(
        make_ohlcv([100.0, 101.0, 102.0]),
        probe,
        BacktestConfig(initial_capital=1000.0),
        symbol="TEST",
    )
    assert probe.future_access_blocked
    assert result.strategy_id == "probe"
