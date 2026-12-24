from __future__ import annotations

import pytest

from backtesting.data import MarketDataFeed, validate_market_data
from backtesting.exceptions import ConfigurationError
from backtesting.models import SignalAction
from backtesting.strategy import SmaCrossoverConfig, SmaCrossoverStrategy, StrategyContext
from tests.backtesting.conftest import make_ohlcv


def _run_strategy(closes):
    frame = make_ohlcv(closes)
    feed = MarketDataFeed(validate_market_data(frame, "TEST"))
    strategy = SmaCrossoverStrategy(SmaCrossoverConfig(fast_window=2, slow_window=3, trade_size=10))
    strategy.on_start()
    emitted = []
    position = 0.0
    for index in range(len(feed)):
        bar = feed.get_bar(index)
        context = StrategyContext(
            symbol="TEST",
            bar_index=index,
            timestamp=bar.timestamp,
            close=bar.close,
            view=feed.view_through(index),
            position_quantity=position,
            cash=1000.0,
            equity=1000.0,
        )
        signals = strategy.on_bar(context)
        emitted.append(signals)
        for signal in signals:
            if signal.action is SignalAction.BUY:
                position += signal.quantity or 0.0
            elif signal.action is SignalAction.SELL:
                position = 0.0
    strategy.on_finish()
    return emitted


def test_sma_crossover_warmup_and_signals():
    signals = _run_strategy([10, 9, 8, 7, 9, 11, 12, 13, 10, 8])

    # No signals during warm-up (first slow_window - 1 bars).
    assert all(len(signals[i]) == 0 for i in range(2))
    # First valid comparison has no prior crossover reference: HOLD only.
    assert [s.action for s in signals[2]] == [SignalAction.HOLD]

    buy_signals = [
        (i, s) for i, row in enumerate(signals) for s in row if s.action is SignalAction.BUY
    ]
    sell_signals = [
        (i, s) for i, row in enumerate(signals) for s in row if s.action is SignalAction.SELL
    ]
    assert [i for i, _ in buy_signals] == [5]
    assert buy_signals[0][1].quantity == 10.0
    assert [i for i, _ in sell_signals] == [8]
    assert sell_signals[0][1].quantity is None

    # HOLD is emitted when warm and no crossover occurs.
    assert [s.action for s in signals[6]] == [SignalAction.HOLD]


def test_sma_crossover_on_start_resets_state():
    frame = make_ohlcv([10, 9, 8, 7, 9, 11, 12, 13, 10, 8])
    feed = MarketDataFeed(validate_market_data(frame, "TEST"))
    strategy = SmaCrossoverStrategy(SmaCrossoverConfig(fast_window=2, slow_window=3, trade_size=10))

    def run_once():
        strategy.on_start()
        out = []
        for index in range(len(feed)):
            bar = feed.get_bar(index)
            context = StrategyContext(
                symbol="TEST",
                bar_index=index,
                timestamp=bar.timestamp,
                close=bar.close,
                view=feed.view_through(index),
                position_quantity=0.0,
                cash=1000.0,
                equity=1000.0,
            )
            out.append(tuple(strategy.on_bar(context)))
        return out

    first = run_once()
    second = run_once()
    assert first == second


@pytest.mark.parametrize(
    "kwargs",
    [
        {"fast_window": 0, "slow_window": 3},
        {"fast_window": 3, "slow_window": 3},
        {"fast_window": 5, "slow_window": 3},
        {"fast_window": 2, "slow_window": 3, "trade_size": 0},
        {"fast_window": 2, "slow_window": 3, "trade_size": float("inf")},
    ],
)
def test_sma_config_validation(kwargs):
    with pytest.raises(ConfigurationError):
        SmaCrossoverConfig(**kwargs)
