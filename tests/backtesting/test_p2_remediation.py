from __future__ import annotations

import math
from dataclasses import FrozenInstanceError
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

import backtesting.engine as engine_module
from backtesting import (
    BacktestConfig,
    DataValidationError,
    EquityPoint,
    TradeRecord,
    run_backtest,
    validate_market_data,
)
from backtesting.data import MarketDataFeed
from backtesting.models import Signal
from backtesting.performance import compute_performance
from tests.backtesting.conftest import make_ohlcv

START = datetime(2024, 1, 1, tzinfo=timezone.utc)


class NoOpStrategy:
    strategy_id = "noop"

    def on_start(self):
        pass

    def on_bar(self, context):
        return ()

    def on_finish(self):
        pass


class ParametricStrategy:
    strategy_id = "parametric"

    def __init__(self, window: int) -> None:
        self.window = window
        self._runtime_state: list[int] = []
        self.callback = lambda: None

    def on_start(self):
        self._runtime_state.clear()

    def on_bar(self, context):
        self._runtime_state.append(context.bar_index)
        return ()

    def on_finish(self):
        pass


class GetConfigStrategy:
    strategy_id = "get_config"

    def get_config(self):
        return {"alpha": 2, "beta": "x"}

    def on_start(self):
        pass

    def on_bar(self, context):
        return ()

    def on_finish(self):
        pass


# P2.1 Run ID provenance


def test_run_id_and_assumptions_include_engine_and_validator_versions(monkeypatch):
    data = make_ohlcv([100.0] * 5)
    base = run_backtest(data, NoOpStrategy(), BacktestConfig(initial_capital=1000.0), symbol="TEST")
    assert "engine_version" in base.assumptions
    assert "validator_version" in base.assumptions
    assert base.assumptions["engine_version"] == engine_module.ENGINE_VERSION

    monkeypatch.setattr(engine_module, "ENGINE_VERSION", "99.0.0")
    with_new_engine = run_backtest(
        data, NoOpStrategy(), BacktestConfig(initial_capital=1000.0), symbol="TEST"
    )
    assert with_new_engine.run_id != base.run_id
    assert with_new_engine.assumptions["engine_version"] == "99.0.0"

    monkeypatch.setattr(engine_module, "VALIDATOR_VERSION", "99.1.0")
    with_new_validator = run_backtest(
        data, NoOpStrategy(), BacktestConfig(initial_capital=1000.0), symbol="TEST"
    )
    assert with_new_validator.run_id != with_new_engine.run_id
    assert with_new_validator.assumptions["validator_version"] == "99.1.0"


def test_explicit_custom_strategy_provenance_is_captured_and_hashed():
    data = make_ohlcv([100.0] * 5)
    config = BacktestConfig(initial_capital=1000.0)
    first = run_backtest(data, ParametricStrategy(window=3), config, symbol="TEST")
    second = run_backtest(data, ParametricStrategy(window=4), config, symbol="TEST")

    assert first.assumptions["strategy_id"] == "parametric"
    assert first.assumptions["strategy_config"] == {"window": 3}
    assert first.assumptions["strategy_class"].endswith("ParametricStrategy")
    assert "callback" not in first.assumptions["strategy_config"]
    assert "_runtime_state" not in first.assumptions["strategy_config"]
    assert first.run_id != second.run_id

    get_config_result = run_backtest(
        data, GetConfigStrategy(), config, symbol="TEST"
    )
    assert get_config_result.assumptions["strategy_config"] == {"alpha": 2, "beta": "x"}


def test_repeated_runs_with_fresh_strategies_are_deterministic():
    data = make_ohlcv([100.0, 101.0, 102.0, 101.0, 103.0])
    config = BacktestConfig(initial_capital=1000.0)
    first = run_backtest(data, ParametricStrategy(window=3), config, symbol="TEST")
    second = run_backtest(data, ParametricStrategy(window=3), config, symbol="TEST")
    assert first.run_id == second.run_id
    assert first.to_dict() == second.to_dict()


# P2.2 Defensively immutable result assumptions


def test_result_assumptions_are_immutable_and_defensively_copied():
    result = run_backtest(
        make_ohlcv([100.0] * 5),
        NoOpStrategy(),
        BacktestConfig(initial_capital=1000.0),
        symbol="TEST",
    )
    with pytest.raises((TypeError, FrozenInstanceError)):
        result.assumptions["symbol"] = "OTHER"  # type: ignore[index]
    with pytest.raises(TypeError):
        result.assumptions["commission"]["rate"] = 0.99  # type: ignore[index]
    with pytest.raises((TypeError, AttributeError)):
        result.assumptions["order_types"].append("limit")  # type: ignore[union-attr]
    with pytest.raises(FrozenInstanceError):
        result.assumptions = {}  # type: ignore[misc]

    exported = result.to_dict()
    exported["assumptions"]["symbol"] = "MUTATED"
    exported["assumptions"]["order_types"].append("limit")
    exported["assumptions"]["commission"]["rate"] = 42.0
    assert result.assumptions["symbol"] == "TEST"
    assert tuple(result.assumptions["order_types"]) == ("market",)
    assert result.assumptions["commission"]["rate"] == 0.0

    # Serializing a mapping with set values remains deterministic.
    assert exported["assumptions"]["symbol"] == "MUTATED"


# P2.3 Timestamp validation and precision


def test_numeric_timestamps_require_explicit_unit():
    frame = make_ohlcv([100.0] * 4)
    epoch_ms = (
        (
            pd.to_datetime(frame["timestamp"], utc=True)
            - pd.Timestamp("1970-01-01", tz="UTC")
        ).dt.total_seconds()
        * 1000.0
    ).astype("int64")
    frame["timestamp"] = epoch_ms

    with pytest.raises(DataValidationError, match="timestamp_unit"):
        validate_market_data(frame, "TEST")

    validated = validate_market_data(frame, "TEST", timestamp_unit="ms")
    assert validated.snapshot.start_timestamp == datetime(2024, 1, 1, tzinfo=timezone.utc)
    assert validated.snapshot.row_count == 4

    with pytest.raises(DataValidationError, match="timestamp_unit"):
        validate_market_data(frame, "TEST", timestamp_unit="centuries")

    string_frame = make_ohlcv([100.0] * 4)
    with pytest.raises(DataValidationError, match="numeric"):
        validate_market_data(string_frame, "TEST", timestamp_unit="ms")


def test_engine_passes_timestamp_unit_config_and_records_it():
    frame = make_ohlcv([100.0] * 4)
    frame["timestamp"] = (
        (
            pd.to_datetime(frame["timestamp"], utc=True)
            - pd.Timestamp("1970-01-01", tz="UTC")
        ).dt.total_seconds()
        * 1000.0
    ).astype("int64")
    result = run_backtest(
        frame,
        NoOpStrategy(),
        BacktestConfig(initial_capital=1000.0, timestamp_unit="ms"),
        symbol="TEST",
    )
    assert result.assumptions["timestamp_unit"] == "ms"
    assert result.equity_curve[0].timestamp == datetime(2024, 1, 1, tzinfo=timezone.utc)


def test_boolean_timestamps_are_rejected():
    frame = make_ohlcv([100.0] * 3)
    frame["timestamp"] = pd.Series([True, False, True], dtype=bool)
    with pytest.raises(DataValidationError, match="boolean"):
        validate_market_data(frame, "TEST", timestamp_unit="s")


@pytest.mark.parametrize("column", ["open", "high", "low", "close", "volume"])
def test_boolean_ohlcv_columns_are_rejected(column):
    frame = make_ohlcv([100.0] * 3)
    frame[column] = [True, True, True]
    with pytest.raises(DataValidationError, match="boolean"):
        validate_market_data(frame, "TEST")


def test_object_dtype_boolean_ohlcv_values_are_rejected():
    frame = make_ohlcv([100.0] * 3)
    frame["close"] = pd.Series([100.0, True, 100.0], dtype=object)
    with pytest.raises(DataValidationError, match="boolean"):
        validate_market_data(frame, "TEST")


def test_timestamps_are_quantized_to_microseconds_consistently():
    nanosecond_times = [
        "2024-01-01 00:00:00.123456789",
        "2024-01-02 00:00:00.000000001",
        "2024-01-03 00:00:00.987654321",
    ]
    frame_a = make_ohlcv([100.0] * 3)
    frame_a["timestamp"] = pd.to_datetime(nanosecond_times, utc=True)
    frame_b = make_ohlcv([100.0] * 3)
    frame_b["timestamp"] = pd.to_datetime(
        [
            "2024-01-01 00:00:00.123456111",
            "2024-01-02 00:00:00.000000999",
            "2024-01-03 00:00:00.987654000",
        ],
        utc=True,
    )

    validated_a = validate_market_data(frame_a, "TEST")
    validated_b = validate_market_data(frame_b, "TEST")
    assert validated_a.snapshot.start_timestamp == datetime(
        2024, 1, 1, 0, 0, 0, 123456, tzinfo=timezone.utc
    )
    assert validated_a.snapshot.end_timestamp.microsecond == 987654
    # Values differing only below microsecond precision quantize to the same
    # canonical timestamps and therefore produce the same provenance hash.
    assert validated_a.snapshot.sha256 == validated_b.snapshot.sha256

    feed = MarketDataFeed(validated_a)
    bar = feed.get_bar(0)
    assert bar.timestamp == validated_a.snapshot.start_timestamp
    assert bar.timestamp.microsecond == 123456


# P2.4 Non-finite public performance inputs


def _curve(equities, initial_capital=100.0):
    points = []
    peak = initial_capital
    for index, equity in enumerate(equities):
        peak = max(peak, equity)
        points.append(
            EquityPoint(
                timestamp=START + timedelta(days=index),
                bar_index=index,
                cash=equity,
                market_value=0.0,
                equity=equity,
                peak_equity=peak,
                drawdown=equity / peak - 1.0,
            )
        )
    return points


def _trade(net_pnl):
    return TradeRecord(
        trade_id="TRD-000001",
        symbol="TEST",
        direction="long",
        entry_timestamp=START,
        entry_bar_index=0,
        exit_timestamp=START + timedelta(days=1),
        exit_bar_index=1,
        quantity=1.0,
        entry_price=100.0,
        exit_price=100.0 + (net_pnl if math.isfinite(net_pnl) else 0.0),
        gross_pnl=net_pnl,
        entry_commission=0.0,
        exit_commission=0.0,
        total_commissions=0.0,
        slippage_cost=0.0,
        net_pnl=net_pnl,
    )


def _metric_config():
    return BacktestConfig(initial_capital=100.0, periods_per_year=2.0)


@pytest.mark.parametrize("initial_capital", [float("nan"), float("inf"), 0.0, -10.0])
def test_non_finite_or_invalid_initial_capital_is_handled(initial_capital):
    metrics, warnings = compute_performance(
        initial_capital=initial_capital,
        final_equity=110.0,
        equity_curve=_curve([105.0, 110.0]),
        trades=[],
        total_fees=0.0,
        total_slippage=0.0,
        config=_metric_config(),
    )
    assert metrics.total_return is None
    assert metrics.max_drawdown is None
    assert any(w.code == "INVALID_INITIAL_CAPITAL" for w in warnings)


@pytest.mark.parametrize("final_equity", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_final_equity_is_handled(final_equity):
    metrics, warnings = compute_performance(
        initial_capital=100.0,
        final_equity=final_equity,
        equity_curve=_curve([105.0, 110.0]),
        trades=[],
        total_fees=0.0,
        total_slippage=0.0,
        config=_metric_config(),
    )
    assert metrics.total_return is None
    assert metrics.annualized_return is None
    assert any(w.code == "NON_FINITE_FINAL_EQUITY" for w in warnings)


def test_non_finite_equity_points_are_handled():
    metrics, warnings = compute_performance(
        initial_capital=100.0,
        final_equity=110.0,
        equity_curve=_curve([105.0, float("nan")]),
        trades=[],
        total_fees=0.0,
        total_slippage=0.0,
        config=_metric_config(),
    )
    assert metrics.max_drawdown is None
    assert metrics.annualized_volatility is None
    assert metrics.sharpe_ratio is None
    assert any(w.code == "NON_FINITE_EQUITY" for w in warnings)


def test_non_finite_trade_pnl_and_costs_are_handled():
    metrics, warnings = compute_performance(
        initial_capital=100.0,
        final_equity=132.0,
        equity_curve=_curve([110.0, 132.0]),
        trades=[_trade(10.0), _trade(float("nan"))],
        total_fees=float("inf"),
        total_slippage=float("nan"),
        config=_metric_config(),
    )
    assert metrics.win_rate is None
    assert metrics.profit_factor is None
    assert metrics.total_fees is None
    assert metrics.total_slippage is None
    assert any(w.code == "NON_FINITE_TRADE_PNL" for w in warnings)
    assert sum(1 for w in warnings if w.code == "NON_FINITE_COST") == 2


# P2.5 Accounting semantics exposed in the result contract


def test_result_exposes_explicit_pnl_and_cost_summary_semantics():
    result = run_backtest(
        make_ohlcv([100.0, 101.0, 99.0, 102.0, 98.0]),
        ParametricStrategy(window=3),
        BacktestConfig(initial_capital=1000.0),
        symbol="TEST",
    )
    data = result.to_dict()
    for field in ("total_pnl", "realized_pnl_gross", "realized_pnl_net", "total_costs"):
        assert field in data
    assert result.total_pnl == pytest.approx(result.final_equity - result.initial_capital)
    assert result.total_costs == pytest.approx(result.total_fees + result.total_slippage)
    assert data["assumptions"]["total_pnl_definition"].startswith(
        "final_equity - initial_capital"
    )
    assert "not deducted a second time" in data["assumptions"]["total_costs_definition"]
    # Slippage is embedded in execution prices, so the trade's gross P&L is
    # already net of embedded slippage; net P&L subtracts commissions only.
    for trade in result.trades:
        assert trade.net_pnl == pytest.approx(
            trade.gross_pnl - trade.total_commissions
        )
