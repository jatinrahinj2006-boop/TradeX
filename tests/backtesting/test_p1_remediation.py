from __future__ import annotations

from datetime import date, datetime, timezone

import pandas as pd
import pytest

from backtesting import (
    AccountingError,
    BacktestConfig,
    CommissionConfig,
    ConfigurationError,
    DataValidationError,
    GapPolicy,
    Signal,
    SignalAction,
    SlippageConfig,
    SpreadConfig,
    run_backtest,
)
from backtesting.data import (
    MarketDataFeed,
    WeekdayCalendar,
    validate_market_data,
)
from backtesting.execution import ExecutionSimulator, NoCommission, PriceAdjustmentModel
from backtesting.models import Bar, ExecutionRecord, OrderSide, OrderStatus
from backtesting.orders import OrderManager
from backtesting.portfolio import PortfolioAccounting
from backtesting.portfolio.models import PortfolioView
from tests.backtesting.conftest import make_ohlcv

TS = datetime(2024, 1, 5, tzinfo=timezone.utc)


class NoOpStrategy:
    strategy_id = "noop"

    def on_start(self):
        pass

    def on_bar(self, context):
        return ()

    def on_finish(self):
        pass


def _execution(
    side,
    quantity,
    price,
    *,
    commission=0.0,
    bar_index=0,
    execution_id=None,
):
    return ExecutionRecord(
        execution_id=execution_id or f"EXEC-{bar_index:06d}",
        order_id=f"ORD-{bar_index:06d}",
        symbol="TEST",
        side=side,
        timestamp=TS,
        bar_index=bar_index,
        quantity=quantity,
        reference_price=price,
        execution_price=price,
        slippage_per_share=0.0,
        notional=quantity * price,
        commission=commission,
        slippage_cost=0.0,
    )


# P1.1 Gap detection


def test_single_missing_interval_boundary_is_detected():
    frame = make_ohlcv([100.0] * 6)
    # Remove Jan 4: Jan 1, 2, 3, 5, 6, 7 -> one delta is exactly 2x median.
    frame = frame.drop(index=3).reset_index(drop=True)
    validated = validate_market_data(frame, "TEST")
    assert len(validated.snapshot.gaps) == 1
    gap = validated.snapshot.gaps[0]
    assert gap.missing_intervals == 1
    assert gap.delta_seconds == pytest.approx(2 * 86400.0)


def test_gap_missing_intervals_count_multiple_missing_bars():
    frame = make_ohlcv([100.0] * 6)
    frame.loc[4, "timestamp"] = frame.loc[3, "timestamp"] + pd.Timedelta(days=4)
    frame.loc[5, "timestamp"] = frame.loc[4, "timestamp"] + pd.Timedelta(days=1)
    validated = validate_market_data(frame, "TEST")
    assert len(validated.snapshot.gaps) == 1
    assert validated.snapshot.gaps[0].missing_intervals == 3
    assert validated.snapshot.gaps[0].delta_seconds == pytest.approx(4 * 86400.0)


def test_single_missing_interval_respects_raise_policy():
    frame = make_ohlcv([100.0] * 6).drop(index=3).reset_index(drop=True)
    with pytest.raises(DataValidationError, match="gaps"):
        validate_market_data(frame, "TEST", gap_policy=GapPolicy.RAISE)


def test_weekday_calendar_does_not_flag_normal_weekend():
    dates = ["2024-01-05", "2024-01-08", "2024-01-09", "2024-01-10"]  # Fri, Mon, Tue, Wed
    frame = make_ohlcv([100.0] * len(dates))
    frame["timestamp"] = pd.to_datetime(dates, utc=True)
    validated = validate_market_data(frame, "TEST", calendar=WeekdayCalendar())
    assert validated.snapshot.gaps == ()
    assert validated.snapshot.bar_interval_seconds == pytest.approx(86400.0)


def test_weekday_calendar_detects_missing_weekday_and_respects_holidays():
    dates = [
        "2024-01-02",
        "2024-01-03",
        "2024-01-04",
        "2024-01-05",
        "2024-01-09",  # Monday Jan 8 missing
        "2024-01-10",
    ]
    frame = make_ohlcv([100.0] * len(dates))
    frame["timestamp"] = pd.to_datetime(dates, utc=True)
    validated = validate_market_data(frame, "TEST", calendar=WeekdayCalendar())
    assert len(validated.snapshot.gaps) == 1
    assert validated.snapshot.gaps[0].missing_intervals == 1

    holiday_calendar = WeekdayCalendar(holidays=frozenset({date(2024, 1, 8)}))
    validated_holiday = validate_market_data(frame, "TEST", calendar=holiday_calendar)
    assert validated_holiday.snapshot.gaps == ()


def test_engine_market_calendar_config_controls_weekend_gap_warnings():
    frame = make_ohlcv([100.0] * 4)
    frame["timestamp"] = pd.to_datetime(
        ["2024-01-05", "2024-01-08", "2024-01-09", "2024-01-10"], utc=True
    )
    continuous = run_backtest(
        frame,
        NoOpStrategy(),
        BacktestConfig(initial_capital=1000.0),
        symbol="TEST",
    )
    assert any(w.code == "DATA_GAP" for w in continuous.warnings)

    weekday = run_backtest(
        frame,
        NoOpStrategy(),
        BacktestConfig(initial_capital=1000.0, market_calendar="weekdays"),
        symbol="TEST",
    )
    assert not any(w.code == "DATA_GAP" for w in weekday.warnings)


# P1.2 MarketDataView isolation


def test_market_data_view_contains_only_visible_prefix_and_is_read_only():
    frame = make_ohlcv([100.0, 101.0, 102.0, 103.0])
    validated = validate_market_data(frame, "TEST")
    feed = MarketDataFeed(validated)
    view = feed.view_through(1)

    assert len(view._arrays["close"]) == 2
    assert list(view._arrays["close"]) == [100.0, 101.0]
    assert len(view._timestamps) == 2
    assert len(view.timestamps()) == 2
    with pytest.raises(TypeError):
        view._arrays["open"] = view._arrays["open"]
    with pytest.raises(ValueError):
        view._arrays["open"][0] = 999.0
    # Even if trusted code re-enables write access on its isolated copy, the
    # feed's own storage is unaffected.
    view._arrays["open"].setflags(write=True)
    view._arrays["open"][0] = 999.0
    assert feed.get_bar(0).open == 100.0
    assert feed.get_bar(2).close == 102.0


def test_market_data_view_history_and_timestamps_are_isolated_copies():
    frame = make_ohlcv([100.0, 101.0, 102.0])
    view = MarketDataFeed(validate_market_data(frame, "TEST")).view_through(1)
    history = view.history("close")
    history[0] = 999.0
    assert view.latest("close") == 101.0
    timestamps = view.timestamps()
    assert timestamps == tuple(timestamps)
    assert len(timestamps) == 2


def test_strategy_cannot_reach_future_through_view_private_arrays():
    frame = make_ohlcv([100.0, 101.0, 102.0])
    feed = MarketDataFeed(validate_market_data(frame, "TEST"))
    view = feed.view_through(0)
    assert list(view._arrays["close"]) == [100.0]
    with pytest.raises(IndexError):
        _ = view._arrays["close"][2]


# P1.3 Annualization validation


def test_default_periods_per_year_rejected_for_minute_data():
    data = make_ohlcv([100.0] * 10, freq="min")
    with pytest.raises(ConfigurationError, match="periods_per_year"):
        run_backtest(
            data,
            NoOpStrategy(),
            BacktestConfig(initial_capital=1000.0),
            symbol="TEST",
        )


def test_minute_data_runs_with_explicit_minute_periods():
    data = make_ohlcv([100.0] * 10, freq="min")
    result = run_backtest(
        data,
        NoOpStrategy(),
        BacktestConfig(
            initial_capital=1000.0,
            periods_per_year=525_600.0,
            bar_frequency="minute",
        ),
        symbol="TEST",
    )
    assert result.metrics.periods_per_year == 525_600.0
    assert not any(w.code.startswith("ANNUALIZATION") for w in result.warnings)


def test_default_periods_per_year_rejected_for_hourly_data():
    data = make_ohlcv([100.0] * 10, freq="h")
    with pytest.raises(ConfigurationError, match="periods_per_year"):
        run_backtest(
            data,
            NoOpStrategy(),
            BacktestConfig(initial_capital=1000.0),
            symbol="TEST",
        )
    result = run_backtest(
        data,
        NoOpStrategy(),
        BacktestConfig(initial_capital=1000.0, periods_per_year=8_760.0, bar_frequency="hourly"),
        symbol="TEST",
    )
    assert result.metrics.periods_per_year == 8_760.0


def test_daily_default_is_valid_and_weekly_requires_weekly_periods():
    daily = run_backtest(
        make_ohlcv([100.0] * 10, freq="D"),
        NoOpStrategy(),
        BacktestConfig(initial_capital=1000.0),
        symbol="TEST",
    )
    assert daily.metrics.periods_per_year == 252.0

    weekly_data = make_ohlcv([100.0] * 10, freq="W")
    with pytest.raises(ConfigurationError, match="periods_per_year"):
        run_backtest(
            weekly_data,
            NoOpStrategy(),
            BacktestConfig(initial_capital=1000.0),
            symbol="TEST",
        )
    weekly = run_backtest(
        weekly_data,
        NoOpStrategy(),
        BacktestConfig(initial_capital=1000.0, periods_per_year=52.0, bar_frequency="weekly"),
        symbol="TEST",
    )
    assert weekly.metrics.periods_per_year == 52.0


def test_explicit_bar_frequency_mismatch_raises_configuration_error():
    data = make_ohlcv([100.0] * 5, freq="min")
    with pytest.raises(ConfigurationError, match="bar_frequency"):
        run_backtest(
            data,
            NoOpStrategy(),
            BacktestConfig(
                initial_capital=1000.0,
                periods_per_year=52.0,
                bar_frequency="weekly",
            ),
            symbol="TEST",
        )


def test_single_bar_frequency_is_not_invented_and_warns():
    result = run_backtest(
        make_ohlcv([100.0]),
        NoOpStrategy(),
        BacktestConfig(initial_capital=1000.0),
        symbol="TEST",
    )
    assert any(w.code == "ANNUALIZATION_FREQUENCY_UNVERIFIED" for w in result.warnings)
    assert result.assumptions["market_calendar"] == "continuous"


# P1.4 Accounting tolerance correctness


def test_cash_tolerance_does_not_allow_overselling():
    portfolio = PortfolioAccounting(1000.0, cash_tolerance=100.0, quantity_tolerance=1e-9)
    portfolio.apply_fill(_execution(OrderSide.BUY, 10.0, 100.0, bar_index=0))
    with pytest.raises(AccountingError):
        portfolio.apply_fill(_execution(OrderSide.SELL, 10.5, 100.0, bar_index=1))
    assert portfolio.quantity("TEST") == pytest.approx(10.0)


def test_small_oversell_is_clipped_and_never_credits_extra_cash():
    portfolio = PortfolioAccounting(
        10000.0,
        cash_tolerance=1e-9,
        quantity_tolerance=1e-9,
    )
    portfolio.apply_fill(_execution(OrderSide.BUY, 10.0, 100.0, bar_index=0))
    cash_before = portfolio.cash
    trade = portfolio.apply_fill(
        _execution(OrderSide.SELL, 10.0 + 5e-10, 100.0, bar_index=1)
    )
    assert trade is not None
    assert trade.quantity == pytest.approx(10.0)
    assert portfolio.quantity("TEST") == 0.0
    assert portfolio.cash == pytest.approx(cash_before + 1000.0)


def test_residual_quantity_is_not_discarded_by_tolerance():
    portfolio = PortfolioAccounting(10000.0, cash_tolerance=1e-9, quantity_tolerance=1e-9)
    portfolio.apply_fill(_execution(OrderSide.BUY, 10.0, 100.0, bar_index=0))
    trade = portfolio.apply_fill(
        _execution(OrderSide.SELL, 10.0 - 5e-10, 100.0, bar_index=1)
    )
    assert trade is not None
    assert trade.quantity == pytest.approx(10.0 - 5e-10)
    assert portfolio.quantity("TEST") == pytest.approx(5e-10)
    assert portfolio.quantity("TEST") > 0.0
    assert portfolio.valuation({"TEST": 100.0}).positions[0].quantity == pytest.approx(5e-10)


def test_sell_cash_normalization_matches_buy_behavior():
    portfolio = PortfolioAccounting(1000.0, cash_tolerance=1e-9, quantity_tolerance=1e-9)
    portfolio.apply_fill(_execution(OrderSide.BUY, 10.0, 100.0, commission=0.0, bar_index=0))
    assert portfolio.cash == 0.0
    # Sale proceeds are 100.0 and commission leaves cash at -5e-10, inside
    # cash_tolerance; it must normalize to zero just like the buy path.
    portfolio.apply_fill(
        _execution(OrderSide.SELL, 1.0, 100.0, commission=100.0000000005, bar_index=1)
    )
    assert portfolio.cash == 0.0
    assert portfolio.quantity("TEST") == pytest.approx(9.0)


def test_order_manager_and_simulator_use_quantity_tolerance_for_saturation():
    manager = OrderManager(max_open_orders_per_symbol=1, quantity_tolerance=1e-9)
    signal = Signal(
        symbol="TEST",
        action=SignalAction.SELL,
        timestamp=TS,
        bar_index=0,
        quantity=10.0 + 5e-10,
    )
    order = manager.submit_signal(
        signal,
        current_bar_index=0,
        timestamp=TS,
        portfolio_view=PortfolioView(cash=0.0, quantities={"TEST": 10.0}),
        symbol="TEST",
    )
    assert order is not None
    assert order.status is OrderStatus.PENDING
    assert order.quantity == pytest.approx(10.0)

    simulator = ExecutionSimulator(
        commission_model=NoCommission(),
        price_adjustment_model=PriceAdjustmentModel(),
        cash_tolerance=1000.0,
        quantity_tolerance=1e-9,
    )
    bar = Bar(index=1, timestamp=TS, open=100.0, high=101.0, low=99.0, close=100.0, volume=1.0)
    outcome = simulator.simulate(
        order,
        bar,
        PortfolioView(cash=0.0, quantities={"TEST": 10.0}),
    )
    assert outcome.execution is not None
    assert outcome.execution.quantity == pytest.approx(10.0)


def test_tolerance_configuration_rejects_invalid_values():
    with pytest.raises(ConfigurationError):
        BacktestConfig(initial_capital=1000.0, quantity_tolerance=-1.0)
    with pytest.raises(ConfigurationError):
        BacktestConfig(initial_capital=1000.0, cash_tolerance=float("inf"))


# P1.5 Nested configuration validation


@pytest.mark.parametrize(
    "kwargs",
    [
        {"commission": None},
        {"slippage": None},
        {"spread": None},
        {"commission": {"model": "none"}},
        {"market_calendar": "exchange"},
        {"bar_frequency": "monthly"},
        {"timestamp_unit": "fortnights"},
    ],
)
def test_config_rejects_invalid_nested_and_frequency_fields(kwargs):
    with pytest.raises(ConfigurationError):
        BacktestConfig(initial_capital=1000.0, **kwargs)
