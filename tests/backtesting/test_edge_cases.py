from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
import pytest

from backtesting import (
    AccountingError,
    BacktestConfig,
    CommissionConfig,
    ConfigurationError,
    DataValidationError,
    OrderValidationError,
    Signal,
    SignalAction,
    StrategyError,
    run_backtest,
)
from backtesting.data import validate_market_data
from backtesting.execution import ExecutionSimulator, FixedCommission, PriceAdjustmentModel
from backtesting.models import Bar, OrderSide, OrderStatus
from backtesting.orders import OrderManager
from backtesting.portfolio import PortfolioAccounting
from backtesting.portfolio.models import PortfolioView
from tests.backtesting.conftest import make_ohlcv

TS = datetime(2024, 1, 2, tzinfo=timezone.utc)


def test_config_rejects_invalid_gap_factor_type_and_commission_conflicts():
    with pytest.raises(ConfigurationError):
        BacktestConfig(initial_capital=100.0, gap_factor="2.0")  # type: ignore[arg-type]

    with pytest.raises(ConfigurationError):
        BacktestConfig(
            initial_capital=100.0,
            commission=CommissionConfig(model="fixed", fixed_amount=5.0, rate=0.01),
        )

    with pytest.raises(ConfigurationError):
        BacktestConfig(
            initial_capital=100.0,
            commission=CommissionConfig(model="percent", rate=0.01, fixed_amount=2.0),
        )


def test_invalid_signal_action_is_rejected_by_oms_and_engine():
    manager = OrderManager()
    bad_signal = Signal(
        symbol="TEST",
        action="buy",  # type: ignore[arg-type]
        timestamp=TS,
        bar_index=0,
        quantity=1.0,
    )
    with pytest.raises(OrderValidationError):
        manager.submit_signal(
            bad_signal,
            current_bar_index=0,
            timestamp=TS,
            portfolio_view=PortfolioView(1000.0, {}),
            symbol="TEST",
        )

    class BadActionStrategy:
        strategy_id = "bad_action"

        def on_start(self):
            pass

        def on_finish(self):
            pass

        def on_bar(self, context):
            return (
                Signal(
                    symbol=context.symbol,
                    action="buy",  # type: ignore[arg-type]
                    timestamp=context.timestamp,
                    bar_index=context.bar_index,
                    quantity=1.0,
                ),
            )

    with pytest.raises(StrategyError):
        run_backtest(
            make_ohlcv([100.0, 101.0]),
            BadActionStrategy(),
            BacktestConfig(initial_capital=1000.0),
            symbol="TEST",
        )


def test_non_sequence_strategy_output_raises_strategy_error():
    class BadOutputStrategy:
        strategy_id = "bad_output"

        def on_start(self):
            pass

        def on_finish(self):
            pass

        def on_bar(self, context):
            return 42

    with pytest.raises(StrategyError):
        run_backtest(
            make_ohlcv([100.0, 101.0]),
            BadOutputStrategy(),
            BacktestConfig(initial_capital=1000.0),
            symbol="TEST",
        )


def test_sell_commission_that_would_make_cash_negative_is_rejected():
    simulator = ExecutionSimulator(
        commission_model=FixedCommission(200.0),
        price_adjustment_model=PriceAdjustmentModel(),
    )
    manager = OrderManager()
    signal = Signal(
        symbol="TEST",
        action=SignalAction.SELL,
        timestamp=TS,
        bar_index=0,
        quantity=1.0,
    )
    order = manager.submit_signal(
        signal,
        current_bar_index=0,
        timestamp=TS,
        portfolio_view=PortfolioView(cash=0.0, quantities={"TEST": 1.0}),
        symbol="TEST",
    )
    assert order.status is OrderStatus.PENDING
    bar = Bar(index=1, timestamp=TS, open=100.0, high=101.0, low=99.0, close=100.0, volume=1.0)
    outcome = simulator.simulate(order, bar, PortfolioView(cash=0.0, quantities={"TEST": 1.0}))
    assert outcome.execution is None
    assert outcome.rejection_reason == "insufficient_cash"

    portfolio = PortfolioAccounting(100.0)
    from backtesting.models import ExecutionRecord

    portfolio.apply_fill(
        ExecutionRecord(
            execution_id="EXEC-000001",
            order_id="ORD-000001",
            symbol="TEST",
            side=OrderSide.BUY,
            timestamp=TS,
            bar_index=0,
            quantity=1.0,
            reference_price=100.0,
            execution_price=100.0,
            slippage_per_share=0.0,
            notional=100.0,
            commission=0.0,
            slippage_cost=0.0,
        )
    )
    with pytest.raises(AccountingError):
        portfolio.apply_fill(
            ExecutionRecord(
                execution_id="EXEC-000002",
                order_id="ORD-000002",
                symbol="TEST",
                side=OrderSide.SELL,
                timestamp=TS,
                bar_index=1,
                quantity=1.0,
                reference_price=100.0,
                execution_price=100.0,
                slippage_per_share=0.0,
                notional=100.0,
                commission=200.0,
                slippage_cost=0.0,
            )
        )


def test_zero_volume_is_valid_and_naive_timestamps_normalize_to_utc():
    frame = make_ohlcv([100.0, 101.0], volumes=[0.0, 0.0])
    frame["timestamp"] = frame["timestamp"].dt.tz_localize(None)
    validated = validate_market_data(frame, "TEST")
    assert validated.snapshot.timezone == "UTC"
    assert str(validated.frame["timestamp"].dt.tz) == "UTC"
    assert (validated.frame["volume"] == 0.0).all()


@pytest.mark.filterwarnings("ignore:Could not infer format")
def test_unparseable_timestamp_is_rejected():
    frame = make_ohlcv([100.0, 101.0])
    frame["timestamp"] = ["not-a-timestamp", "also-bad"]
    with pytest.raises(DataValidationError):
        validate_market_data(frame, "TEST")


def test_partial_sell_integration_produces_two_trade_records():
    class PartialSellStrategy:
        strategy_id = "partial_sell"

        def __init__(self):
            self._done = set()

        def on_start(self):
            self._done = set()

        def on_finish(self):
            pass

        def on_bar(self, context):
            if context.bar_index == 0 and 0 not in self._done:
                self._done.add(0)
                return (
                    Signal(
                        symbol=context.symbol,
                        action=SignalAction.BUY,
                        timestamp=context.timestamp,
                        bar_index=0,
                        quantity=10.0,
                    ),
                )
            if context.bar_index == 2 and 2 not in self._done:
                self._done.add(2)
                return (
                    Signal(
                        symbol=context.symbol,
                        action=SignalAction.SELL,
                        timestamp=context.timestamp,
                        bar_index=2,
                        quantity=4.0,
                    ),
                )
            if context.bar_index == 4 and 4 not in self._done:
                self._done.add(4)
                return (
                    Signal(
                        symbol=context.symbol,
                        action=SignalAction.SELL,
                        timestamp=context.timestamp,
                        bar_index=4,
                        quantity=6.0,
                    ),
                )
            return ()

    data = make_ohlcv(
        closes=[100.0, 110.0, 100.0, 120.0, 100.0, 110.0],
        opens=[100.0, 110.0, 100.0, 120.0, 100.0, 110.0],
        highs=[101.0, 111.0, 101.0, 121.0, 101.0, 111.0],
        lows=[99.0, 109.0, 99.0, 119.0, 99.0, 109.0],
    )
    result = run_backtest(
        data,
        PartialSellStrategy(),
        BacktestConfig(initial_capital=10000.0),
        symbol="TEST",
    )
    assert len(result.executions) == 3
    assert len(result.trades) == 2
    assert [trade.quantity for trade in result.trades] == [4.0, 6.0]
    assert [trade.gross_pnl for trade in result.trades] == pytest.approx([40.0, 0.0])
    assert result.open_positions == ()
    assert result.final_equity == pytest.approx(10040.0)
