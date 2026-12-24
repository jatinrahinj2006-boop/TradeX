from __future__ import annotations

import pytest

from backtesting import BacktestStatus
from examples.backtesting.run_sma_crossover import build_example_data, run_example


def test_reproducible_example_backtest():
    first = run_example()
    second = run_example()

    assert first.to_dict() == second.to_dict()
    assert first.status is BacktestStatus.COMPLETED
    assert first.warnings == ()
    assert first.final_equity == pytest.approx(9987.0)
    assert first.total_return == pytest.approx(-0.0013)
    assert first.total_fees == pytest.approx(2.0)
    assert first.total_slippage == pytest.approx(1.0)
    assert first.metrics.trade_count == 1
    assert len(first.orders) == 2
    assert len(first.executions) == 2
    assert len(first.trades) == 1
    assert first.trades[0].gross_pnl == pytest.approx(-11.0)
    assert first.trades[0].net_pnl == pytest.approx(-13.0)
    assert [execution.bar_index for execution in first.executions] == [6, 9]
    assert [execution.execution_price for execution in first.executions] == pytest.approx(
        [11.05, 9.95]
    )
    assert first.open_positions == ()


def test_example_data_is_deterministic_and_valid():
    first = build_example_data()
    second = build_example_data()
    assert first.equals(second)
    assert len(first) == 10
