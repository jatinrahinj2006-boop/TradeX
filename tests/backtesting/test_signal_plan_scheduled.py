from __future__ import annotations

from dataclasses import FrozenInstanceError
from datetime import datetime, timedelta, timezone

import pytest

from backtesting import (
    BacktestConfig,
    BacktestEngine,
    DataValidationError,
    GapPolicy,
    ScheduledSignalStrategy,
    SignalAction,
    SignalPlan,
    SignalPlanError,
    SignalSeries,
    validate_market_data,
)
from research import (
    SmaCrossoverParams,
    generate_sma_crossover_signals,
    validate_signal_alignment,
)
from tests.backtesting.conftest import make_ohlcv

TS = datetime(2024, 1, 1, tzinfo=timezone.utc)


def _series(
    data,
    actions,
    *,
    symbol="TEST",
    strategy_id="manual",
    include_hash=True,
    parameter_provenance=None,
):
    validated = data if hasattr(data, "snapshot") else validate_market_data(data, symbol)
    timestamps = validated.frame["timestamp"]
    index_actions = dict(actions)
    plans = []
    for bar_index in sorted(index_actions):
        action, quantity = index_actions[bar_index]
        plans.append(
            SignalPlan(
                bar_index=bar_index,
                timestamp=timestamps.iloc[bar_index].to_pydatetime(),
                symbol=symbol,
                action=action,
                quantity=quantity,
                reason="manual",
                strategy_id=strategy_id,
                parameter_provenance=parameter_provenance or {"manual": True},
            )
        )
    return SignalSeries(
        symbol=symbol,
        strategy_id=strategy_id,
        signals=tuple(plans),
        parameter_provenance=parameter_provenance or {"manual": True},
        data_sha256=validated.snapshot.sha256 if include_hash else None,
        bar_count=validated.snapshot.row_count,
    )


def test_signal_plan_and_series_are_immutable_and_normalize_values():
    plan = SignalPlan(
        bar_index=0,
        timestamp=TS,
        symbol="TEST",
        action="buy",
        quantity=2,
        reason="entry",
        strategy_id="manual",
        parameter_provenance={"nested": {"x": 1}, "values": [1, 2]},
    )
    assert plan.action is SignalAction.BUY
    assert plan.quantity == 2.0
    with pytest.raises(FrozenInstanceError):
        plan.bar_index = 1  # type: ignore[misc]
    with pytest.raises(TypeError):
        plan.parameter_provenance["new"] = 1  # type: ignore[index]
    with pytest.raises(TypeError):
        plan.parameter_provenance["nested"]["x"] = 2  # type: ignore[index]
    with pytest.raises(TypeError):
        plan.parameter_provenance["values"][0] = 9  # type: ignore[index]

    series = SignalSeries(
        symbol="TEST",
        strategy_id="manual",
        signals=[plan],
        parameter_provenance={"nested": {"x": 1}, "values": [1, 2]},
        data_sha256="abc",
        bar_count=2,
    )
    assert isinstance(series.signals, tuple)
    with pytest.raises(FrozenInstanceError):
        series.symbol = "OTHER"  # type: ignore[misc]
    with pytest.raises(AttributeError):
        series.signals.append(plan)  # type: ignore[union-attr]
    with pytest.raises(TypeError):
        series.parameter_provenance["new"] = 1  # type: ignore[index]
    with pytest.raises(TypeError):
        series.parameter_provenance["nested"]["x"] = 2  # type: ignore[index]


@pytest.mark.parametrize(
    "overrides",
    [
        {"bar_index": -1},
        {"bar_index": True},
        {"timestamp": datetime(2024, 1, 1)},
        {"timestamp": "2024-01-01T00:00:00+00:00"},
        {"symbol": ""},
        {"symbol": "   "},
        {"strategy_id": ""},
        {"action": "invalid"},
        {"action": None},
        {"action": "hold", "quantity": 1.0},
        {"action": "buy", "quantity": None},
        {"action": "buy", "quantity": 0.0},
        {"action": "buy", "quantity": -5.0},
        {"action": "buy", "quantity": True},
        {"action": "buy", "quantity": float("nan")},
        {"action": "buy", "quantity": float("inf")},
        {"reason": 42},
        {"parameter_provenance": ["not", "a", "mapping"]},
    ],
)
def test_signal_plan_rejects_invalid_plans(overrides):
    kwargs = {
        "bar_index": 0,
        "timestamp": TS,
        "symbol": "TEST",
        "action": SignalAction.BUY,
        "quantity": 1.0,
        "reason": "entry",
        "strategy_id": "manual",
        "parameter_provenance": {"a": 1},
    }
    kwargs.update(overrides)
    with pytest.raises(SignalPlanError):
        SignalPlan(**kwargs)


def test_signal_plan_accepts_hold_and_optional_sell_quantity():
    hold = SignalPlan(
        bar_index=0,
        timestamp=TS,
        symbol="TEST",
        action="hold",
        strategy_id="manual",
    )
    sell = SignalPlan(
        bar_index=0,
        timestamp=TS,
        symbol="TEST",
        action=SignalAction.SELL,
        strategy_id="manual",
    )
    assert hold.quantity is None and hold.action is SignalAction.HOLD
    assert sell.quantity is None and sell.action is SignalAction.SELL


def test_signal_series_rejects_invalid_or_unsorted_members():
    base = SignalPlan(
        bar_index=1,
        timestamp=TS,
        symbol="TEST",
        action=SignalAction.BUY,
        quantity=1.0,
        strategy_id="manual",
    )
    with pytest.raises(SignalPlanError):
        SignalSeries(symbol="TEST", strategy_id="manual", signals=["not-a-plan"])  # type: ignore[list-item]
    with pytest.raises(SignalPlanError):
        SignalSeries(symbol="OTHER", strategy_id="manual", signals=[base])
    with pytest.raises(SignalPlanError):
        SignalSeries(symbol="TEST", strategy_id="OTHER", signals=[base])

    duplicate_index = SignalPlan(
        bar_index=1,
        timestamp=TS + timedelta(days=1),
        symbol="TEST",
        action=SignalAction.HOLD,
        strategy_id="manual",
    )
    with pytest.raises(SignalPlanError):
        SignalSeries(symbol="TEST", strategy_id="manual", signals=[base, duplicate_index])

    earlier_timestamp = SignalPlan(
        bar_index=2,
        timestamp=TS - timedelta(days=1),
        symbol="TEST",
        action=SignalAction.HOLD,
        strategy_id="manual",
    )
    with pytest.raises(SignalPlanError):
        SignalSeries(symbol="TEST", strategy_id="manual", signals=[base, earlier_timestamp])

    with pytest.raises(SignalPlanError):
        SignalSeries(
            symbol="TEST",
            strategy_id="manual",
            signals=[base],
            bar_count=1,
        )
    with pytest.raises(SignalPlanError):
        SignalSeries(
            symbol="TEST",
            strategy_id="manual",
            signals=[base],
            bar_count=True,  # type: ignore[arg-type]
        )
    with pytest.raises(SignalPlanError):
        SignalSeries(
            symbol="TEST",
            strategy_id="manual",
            signals=[base],
            data_sha256="",
        )


def test_vectorized_sma_signal_generation_is_aligned_and_causal():
    closes = [10.0, 9.0, 8.0, 11.0, 12.0, 9.0, 8.0, 10.0, 12.0, 11.0, 9.0]
    original = make_ohlcv(closes)
    validated = validate_market_data(original, "TEST")
    params = SmaCrossoverParams(fast_window=2, slow_window=3, trade_size=5.0)
    series = generate_sma_crossover_signals(validated, params)
    assert series.symbol == "TEST"
    assert series.bar_count == len(original)
    assert series.data_sha256 == validated.snapshot.sha256
    assert series.parameter_provenance["fast_window"] == 2
    assert series.parameter_provenance["slow_window"] == 3
    assert series.parameter_provenance["trade_size"] == 5.0
    assert series.signals[0].bar_index == 2
    assert series.signals[-1].bar_index == len(original) - 1
    assert all(plan.parameter_provenance == series.parameter_provenance for plan in series)

    altered_closes = list(closes)
    altered_closes[6:] = [500.0, 400.0, 300.0, 600.0, 200.0]
    altered = validate_market_data(make_ohlcv(altered_closes), "TEST")
    changed = generate_sma_crossover_signals(altered, params)
    before = [plan for plan in series if plan.bar_index <= 5]
    after = [plan for plan in changed if plan.bar_index <= 5]
    assert [p.to_dict() for p in before] == [p.to_dict() for p in after]
    assert series.data_sha256 != changed.data_sha256


def test_vectorized_sma_actions_and_offsets_on_known_crossovers():
    data = make_ohlcv([10.0, 9.0, 11.0, 12.0, 10.0, 9.0])
    validated = validate_market_data(data, "TEST")
    series = generate_sma_crossover_signals(
        validated, SmaCrossoverParams(fast_window=1, slow_window=2, trade_size=7.0)
    )
    assert [plan.bar_index for plan in series.signals] == [1, 2, 3, 4, 5]
    assert [plan.action for plan in series.signals] == [
        SignalAction.HOLD,
        SignalAction.BUY,
        SignalAction.HOLD,
        SignalAction.SELL,
        SignalAction.HOLD,
    ]
    buy = series.signals[1]
    assert buy.bar_index == 2
    assert buy.quantity == 7.0
    assert buy.reason.startswith("fast_sma_crossed_above_slow_sma")
    sell = series.signals[3]
    assert sell.bar_index == 4
    assert sell.quantity is None
    assert sell.reason.startswith("fast_sma_crossed_below_slow_sma")


def test_exact_alignment_validation_rejects_every_mismatch():
    data = make_ohlcv([10.0, 9.0, 11.0, 12.0, 10.0])
    validated = validate_market_data(data, "TEST")
    series = _series(validated, {0: (SignalAction.BUY, 1.0)})
    assert validate_signal_alignment(series, validated) is validated
    assert validate_signal_alignment(series, data).snapshot.sha256 == validated.snapshot.sha256

    other_symbol = validate_market_data(data, "OTHER")
    with pytest.raises(SignalPlanError, match="symbol"):
        series.validate_against(other_symbol)

    changed_frame = data.copy()
    changed_frame.loc[2, "close"] = 999.0
    changed_frame.loc[2, "high"] = 1000.0
    changed = validate_market_data(changed_frame, "TEST")
    with pytest.raises(SignalPlanError, match="data_sha256"):
        series.validate_against(changed)
    with pytest.raises(SignalPlanError, match="data_sha256"):
        validate_signal_alignment(series, changed_frame, symbol="TEST")

    wrong_count = SignalSeries(
        symbol="TEST",
        strategy_id="manual",
        signals=series.signals,
        bar_count=len(data) - 1,
    )
    with pytest.raises(SignalPlanError, match="bar_count"):
        wrong_count.validate_against(validated)

    wrong_timestamp = SignalSeries(
        symbol="TEST",
        strategy_id="manual",
        signals=[
            SignalPlan(
                bar_index=0,
                timestamp=validated.frame["timestamp"].iloc[0].to_pydatetime()
                + timedelta(days=1),
                symbol="TEST",
                action=SignalAction.BUY,
                quantity=1.0,
                strategy_id="manual",
            )
        ],
    )
    with pytest.raises(SignalPlanError, match="timestamp"):
        wrong_timestamp.validate_against(validated)

    outside = SignalSeries(
        symbol="TEST",
        strategy_id="manual",
        signals=[
            SignalPlan(
                bar_index=len(data),
                timestamp=validated.frame["timestamp"].iloc[-1].to_pydatetime()
                + timedelta(days=1),
                symbol="TEST",
                action=SignalAction.BUY,
                quantity=1.0,
                strategy_id="manual",
            )
        ],
    )
    with pytest.raises(SignalPlanError, match="outside dataset"):
        outside.validate_against(validated)


def test_engine_rejects_dataset_mismatch_for_scheduled_replay_without_explicit_validation():
    data = make_ohlcv([10.0, 9.0, 11.0, 12.0, 10.0])
    validated = validate_market_data(data, "TEST")
    series = generate_sma_crossover_signals(
        validated, SmaCrossoverParams(fast_window=1, slow_window=2, trade_size=1.0)
    )
    changed_frame = data.copy()
    changed_frame.loc[4, "close"] = 500.0
    changed_frame.loc[4, "high"] = 501.0
    strategy = ScheduledSignalStrategy(series)
    with pytest.raises(SignalPlanError, match="data_sha256"):
        BacktestEngine().run(
            changed_frame, strategy, BacktestConfig(initial_capital=1000.0), symbol="TEST"
        )
    # The same mismatch is caught before on_start even via run_validated.
    with pytest.raises(SignalPlanError, match="data_sha256"):
        BacktestEngine().run_validated(
            validate_market_data(changed_frame, "TEST"),
            ScheduledSignalStrategy(series),
            BacktestConfig(initial_capital=1000.0),
        )


def test_signal_at_bar_i_executes_no_earlier_than_bar_i_plus_one():
    data = make_ohlcv(
        closes=[10.0, 9.0, 11.0, 12.0, 10.0, 9.0],
        opens=[10.0, 10.0, 9.0, 12.0, 12.0, 10.0],
    )
    validated = validate_market_data(data, "TEST")
    series = generate_sma_crossover_signals(
        validated, SmaCrossoverParams(fast_window=1, slow_window=2, trade_size=7.0)
    )
    buy_plan = next(plan for plan in series if plan.action is SignalAction.BUY)
    assert buy_plan.bar_index == 2
    result = BacktestEngine().run_validated(
        validated,
        ScheduledSignalStrategy(series, validate_against=validated),
        BacktestConfig(initial_capital=1000.0),
    )
    assert len(result.orders) == 2
    buy_order = result.orders[0]
    assert buy_order.signal_bar_index == buy_plan.bar_index
    assert buy_order.eligible_bar_index == buy_plan.bar_index + 1
    buy_execution = result.executions[0]
    assert buy_execution.bar_index == buy_plan.bar_index + 1
    assert buy_execution.reference_price == pytest.approx(12.0)
    assert all(execution.bar_index >= execution_order.eligible_bar_index for execution, execution_order in zip(result.executions, result.orders))
    # Bar 2 equity still reflects only cash: the order could not fill at bar 2.
    assert result.equity_curve[2].equity == pytest.approx(1000.0)
    assert result.equity_curve[2].market_value == 0.0


def test_scheduled_strategy_prevents_duplicate_or_pyramiding_entries_by_default():
    data = make_ohlcv([10.0, 11.0, 12.0, 13.0])
    validated = validate_market_data(data, "TEST")
    series = _series(
        validated,
        {
            0: (SignalAction.BUY, 5.0),
            1: (SignalAction.BUY, 5.0),
            2: (SignalAction.HOLD, None),
            3: (SignalAction.HOLD, None),
        },
    )
    config = BacktestConfig(initial_capital=10_000.0)
    result = BacktestEngine().run_validated(
        validated,
        ScheduledSignalStrategy(series),
        config,
    )
    assert len(result.orders) == 1
    assert len(result.executions) == 1
    assert result.open_positions[0].quantity == pytest.approx(5.0)

    pyramiding = BacktestEngine().run_validated(
        validated,
        ScheduledSignalStrategy(series, reject_pyramiding=False),
        config,
    )
    assert len(pyramiding.orders) == 2
    assert len(pyramiding.executions) == 2
    assert pyramiding.open_positions[0].quantity == pytest.approx(10.0)


def test_scheduled_future_plans_cannot_change_earlier_orders_or_equity():
    data = make_ohlcv([10.0, 11.0, 12.0, 13.0, 14.0])
    validated = validate_market_data(data, "TEST")
    early_only = _series(
        validated,
        {
            0: (SignalAction.BUY, 2.0),
            1: (SignalAction.HOLD, None),
            2: (SignalAction.HOLD, None),
            3: (SignalAction.HOLD, None),
            4: (SignalAction.HOLD, None),
        },
    )
    with_future_sell = _series(
        validated,
        {
            0: (SignalAction.BUY, 2.0),
            1: (SignalAction.HOLD, None),
            2: (SignalAction.SELL, None),
            3: (SignalAction.HOLD, None),
            4: (SignalAction.HOLD, None),
        },
    )
    config = BacktestConfig(initial_capital=1000.0)
    first = BacktestEngine().run_validated(
        validated, ScheduledSignalStrategy(early_only), config
    )
    second = BacktestEngine().run_validated(
        validated, ScheduledSignalStrategy(with_future_sell), config
    )
    assert first.orders[0].to_dict() == second.orders[0].to_dict()
    assert first.executions[0].to_dict() == second.executions[0].to_dict()
    # Through bar 2 close (the bar whose plan changed), equity is identical.
    assert [point.to_dict() for point in first.equity_curve[:3]] == [
        point.to_dict() for point in second.equity_curve[:3]
    ]
    assert [point.equity for point in first.equity_curve[3:]] != [
        point.equity for point in second.equity_curve[3:]
    ]


def test_scheduled_strategy_reuse_resets_state_and_is_deterministic():
    data = make_ohlcv([10.0, 9.0, 11.0, 12.0, 10.0, 9.0, 10.0, 12.0])
    validated = validate_market_data(data, "TEST")
    series = generate_sma_crossover_signals(
        validated, SmaCrossoverParams(fast_window=1, slow_window=2, trade_size=2.0)
    )
    config = BacktestConfig(initial_capital=5000.0)
    reusable = ScheduledSignalStrategy(series)
    first = BacktestEngine().run_validated(validated, reusable, config)
    second = BacktestEngine().run_validated(validated, reusable, config)
    fresh = BacktestEngine().run_validated(
        validated, ScheduledSignalStrategy(series), config
    )
    assert first.to_dict() == second.to_dict() == fresh.to_dict()
    assert first.run_id == second.run_id == fresh.run_id


def test_scheduled_strategy_rejects_invalid_construction_and_run_inputs():
    validated = validate_market_data(make_ohlcv([10.0, 11.0]), "TEST")
    series = _series(validated, {0: (SignalAction.HOLD, None)})
    with pytest.raises(SignalPlanError):
        ScheduledSignalStrategy("not-a-series")  # type: ignore[arg-type]
    with pytest.raises(SignalPlanError):
        ScheduledSignalStrategy(series, reject_pyramiding="yes")  # type: ignore[arg-type]
    with pytest.raises(SignalPlanError):
        ScheduledSignalStrategy(series, validate_against="not-data")  # type: ignore[arg-type]
    with pytest.raises(SignalPlanError):
        ScheduledSignalStrategy(series).validate_data("not-validated")  # type: ignore[arg-type]


def test_run_validated_reuses_data_safely_and_honours_gap_policy():
    source = make_ohlcv(
        [10.0, 11.0, 12.0, 13.0],
        opens=[10.0, 11.0, 12.0, 13.0],
    )
    validated = validate_market_data(source, "TEST")
    # Mutating the source after validation cannot alter the validated copy.
    source.loc[:, "close"] = 999.0
    series = _series(validated, {0: (SignalAction.BUY, 1.0)})
    config = BacktestConfig(initial_capital=1000.0)
    result = BacktestEngine().run_validated(
        validated, ScheduledSignalStrategy(series), config
    )
    assert result.data_snapshot.sha256 == validated.snapshot.sha256
    assert result.executions[0].reference_price == pytest.approx(11.0)

    gap_frame = make_ohlcv([10.0, 11.0, 12.0, 13.0, 14.0])
    gap_frame = gap_frame.drop(index=[2]).reset_index(drop=True)
    gap_validated = validate_market_data(gap_frame, "TEST", gap_policy=GapPolicy.WARN)
    assert gap_validated.snapshot.gaps
    with pytest.raises(DataValidationError):
        BacktestEngine().run_validated(
            gap_validated,
            ScheduledSignalStrategy(_series(gap_validated, {})),
            BacktestConfig(initial_capital=1000.0, gap_policy=GapPolicy.RAISE),
        )
