from __future__ import annotations

import pytest

from backtesting import (
    BacktestConfig,
    BacktestEngine,
    CommissionConfig,
    ScheduledSignalStrategy,
    SignalAction,
    SignalPlanError,
    SlippageConfig,
    SmaCrossoverConfig,
    SmaCrossoverStrategy,
    SpreadConfig,
    run_backtest,
    validate_market_data,
)
from research import (
    RankingCriterion,
    SmaCrossoverParams,
    generate_sma_crossover_signals,
    run_sma_crossover_sweep,
    validate_signal_alignment,
)
from tests.backtesting.conftest import make_ohlcv


CLOSES = [
    10.0, 9.0, 8.0, 7.0, 9.0, 11.0, 12.0, 13.0, 10.0, 8.0,
    7.0, 9.0, 12.0, 13.0, 11.0, 9.0, 8.0, 10.0, 11.0, 12.0,
    10.0, 9.0, 8.0, 10.0, 12.0, 14.0, 13.0, 11.0, 9.0, 8.0,
    10.0, 12.0, 11.0, 13.0, 12.0, 10.0, 9.0, 8.0,
]


class RecordingSmaCrossoverStrategy(SmaCrossoverStrategy):
    """Reference strategy that records the signals it actually emitted."""

    def __init__(self, config: SmaCrossoverConfig | None = None) -> None:
        super().__init__(config)
        self.recorded = []

    def on_start(self) -> None:
        super().on_start()
        self.recorded = []

    def on_bar(self, context):
        emitted = super().on_bar(context)
        self.recorded.extend(emitted)
        return emitted


def _cost_config() -> BacktestConfig:
    return BacktestConfig(
        initial_capital=10_000.0,
        commission=CommissionConfig(model="fixed", fixed_amount=1.0),
        slippage=SlippageConfig(per_share=0.02),
        spread=SpreadConfig(half_spread_bps=5.0),
        periods_per_year=252.0,
    )


@pytest.mark.parametrize(
    ("fast_window", "slow_window", "trade_size"),
    [(1, 2, 5.0), (2, 3, 7.0), (3, 5, 4.0)],
)
def test_reference_vectorized_and_scheduled_sma_parity(
    fast_window, slow_window, trade_size
):
    data = make_ohlcv(CLOSES)
    validated = validate_market_data(data, "PARITY")
    params = SmaCrossoverParams(
        fast_window=fast_window,
        slow_window=slow_window,
        trade_size=trade_size,
    )
    series = generate_sma_crossover_signals(validated, params)
    validate_signal_alignment(series, validated)

    strategy_config = SmaCrossoverConfig(
        fast_window=fast_window,
        slow_window=slow_window,
        trade_size=trade_size,
    )
    recording_strategy = RecordingSmaCrossoverStrategy(strategy_config)
    config = _cost_config()
    reference = run_backtest(data, recording_strategy, config, symbol="PARITY")
    scheduled_strategy = ScheduledSignalStrategy(series, validate_against=validated)
    scheduled = BacktestEngine().run_validated(validated, scheduled_strategy, config)

    # Exact emitted-signal parity (indices, timestamps, actions, quantities, reasons).
    emitted_records = [
        (
            signal.bar_index,
            signal.timestamp,
            signal.symbol,
            signal.action,
            signal.quantity,
            signal.reason,
        )
        for signal in recording_strategy.recorded
    ]
    vector_records = [
        (
            plan.bar_index,
            plan.timestamp,
            plan.symbol,
            plan.action,
            plan.quantity,
            plan.reason,
        )
        for plan in series.signals
    ]
    assert emitted_records == vector_records

    # Identical authoritative engine results, including costs, accounting, and timing.
    for field_name in (
        "initial_capital",
        "final_equity",
        "equity_curve",
        "trades",
        "orders",
        "executions",
        "total_return",
        "total_fees",
        "total_slippage",
        "metrics",
        "open_positions",
        "total_pnl",
        "realized_pnl_gross",
        "realized_pnl_net",
        "total_costs",
        "warnings",
        "status",
        "data_snapshot",
    ):
        assert getattr(reference, field_name) == getattr(scheduled, field_name), field_name

    # Every actionable plan maps 1:1 to an order eligible no earlier than next bar.
    actionable = [
        plan
        for plan in series.signals
        if plan.action in (SignalAction.BUY, SignalAction.SELL)
    ]
    assert len(actionable) > 0
    assert len(reference.orders) == len(actionable) == len(scheduled.orders)
    for order, plan in zip(reference.orders, actionable):
        assert order.signal_bar_index == plan.bar_index
        assert order.eligible_bar_index == plan.bar_index + 1
    for execution in reference.executions:
        matching_order = next(o for o in reference.orders if o.order_id == execution.order_id)
        assert execution.bar_index >= matching_order.eligible_bar_index
        assert execution.bar_index >= matching_order.signal_bar_index + 1
        quoted_plan = next(p for p in actionable if p.bar_index == matching_order.signal_bar_index)
        assert quoted_plan.timestamp < execution.timestamp


def test_scheduled_replay_never_executes_inside_the_signal_bar():
    data = make_ohlcv(
        closes=[10.0, 9.0, 11.0, 12.0, 10.0, 9.0],
        opens=[10.0, 10.0, 9.0, 12.0, 12.0, 10.0],
    )
    validated = validate_market_data(data, "PARITY")
    series = generate_sma_crossover_signals(
        validated, SmaCrossoverParams(fast_window=1, slow_window=2, trade_size=2.0)
    )
    buy_plan = next(plan for plan in series if plan.action is SignalAction.BUY)
    config = BacktestConfig(initial_capital=1000.0)
    result = BacktestEngine().run_validated(
        validated, ScheduledSignalStrategy(series), config
    )
    buy_order = next(order for order in result.orders if order.side.value == "buy")
    assert buy_order.signal_bar_index == buy_plan.bar_index == 2
    assert buy_order.eligible_bar_index == 3
    buy_execution = result.executions[0]
    assert buy_execution.bar_index == 3
    assert buy_execution.reference_price == pytest.approx(12.0)
    assert result.equity_curve[2].cash == pytest.approx(1000.0)
    assert result.equity_curve[2].market_value == pytest.approx(0.0)


def test_future_data_changes_do_not_leak_into_earlier_signals_or_replay_orders():
    cut = 20
    original_closes = list(CLOSES)
    altered_closes = list(CLOSES)
    altered_closes[cut + 1 :] = [200.0, 190.0, 210.0, 180.0, 220.0] * 4
    altered_closes = altered_closes[: len(CLOSES)]
    original = validate_market_data(make_ohlcv(original_closes), "PARITY")
    altered = validate_market_data(make_ohlcv(altered_closes), "PARITY")
    params = SmaCrossoverParams(fast_window=2, slow_window=3, trade_size=3.0)
    original_series = generate_sma_crossover_signals(original, params)
    altered_series = generate_sma_crossover_signals(altered, params)

    original_prefix = [
        plan.to_dict() for plan in original_series if plan.bar_index <= cut
    ]
    altered_prefix = [plan.to_dict() for plan in altered_series if plan.bar_index <= cut]
    assert original_prefix == altered_prefix
    assert original.snapshot.sha256 != altered.snapshot.sha256
    assert original_series.data_sha256 != altered_series.data_sha256

    config = _cost_config()
    first = BacktestEngine().run_validated(
        original, ScheduledSignalStrategy(original_series), config
    )
    second = BacktestEngine().run_validated(
        altered, ScheduledSignalStrategy(altered_series), config
    )
    assert [point.to_dict() for point in first.equity_curve[: cut + 1]] == [
        point.to_dict() for point in second.equity_curve[: cut + 1]
    ]
    first_orders = [
        order.to_dict() for order in first.orders if order.signal_bar_index <= cut
    ]
    second_orders = [
        order.to_dict() for order in second.orders if order.signal_bar_index <= cut
    ]
    assert first_orders == second_orders


def test_dataset_alignment_mismatches_are_rejected_before_execution():
    data = make_ohlcv(CLOSES)
    validated = validate_market_data(data, "PARITY")
    series = generate_sma_crossover_signals(
        validated, SmaCrossoverParams(fast_window=2, slow_window=3, trade_size=3.0)
    )
    assert validate_signal_alignment(series, data).snapshot.sha256 == validated.snapshot.sha256

    changed = data.copy()
    changed.loc[len(changed) - 1, "close"] = 999.0
    changed.loc[len(changed) - 1, "high"] = 1000.0
    with pytest.raises(SignalPlanError):
        BacktestEngine().run(
            changed,
            ScheduledSignalStrategy(series),
            BacktestConfig(initial_capital=10_000.0),
            symbol="PARITY",
        )
    with pytest.raises(SignalPlanError):
        BacktestEngine().run(
            data,
            ScheduledSignalStrategy(series),
            BacktestConfig(initial_capital=10_000.0),
            symbol="OTHER",
        )

    mismatched_index = type(series)(
        symbol=series.symbol,
        strategy_id=series.strategy_id,
        signals=(
            series.signals[0],
            # Keep timestamps increasing but skip an index so index/timestamp
            # alignment with the dataset is broken.
            type(series.signals[0])(
                bar_index=series.signals[1].bar_index + 1,
                timestamp=series.signals[1].timestamp,
                symbol=series.symbol,
                action=SignalAction.HOLD,
                strategy_id=series.strategy_id,
            ),
        ),
        bar_count=series.bar_count,
    )
    with pytest.raises(SignalPlanError, match="timestamp"):
        mismatched_index.validate_against(validated)


def test_deterministic_batch_runs_ranking_and_parameter_provenance():
    data = make_ohlcv(CLOSES)
    config = _cost_config()
    criteria = [RankingCriterion("total_return", "max")]
    tie_breakers = [RankingCriterion("total_fees", "min")]
    first = run_sma_crossover_sweep(
        data,
        symbol="PARITY",
        config=config,
        fast_windows=[1, 2, 3],
        slow_windows=[2, 3, 5],
        trade_sizes=[3.0, 5.0],
        criteria=criteria,
        tie_breakers=tie_breakers,
    )
    second = run_sma_crossover_sweep(
        data,
        symbol="PARITY",
        config=config,
        fast_windows=[1, 2, 3],
        slow_windows=[2, 3, 5],
        trade_sizes=[3.0, 5.0],
        criteria=criteria,
        tie_breakers=tie_breakers,
    )
    assert first.to_dict() == second.to_dict()
    assert [entry.rank for entry in first.ranked] == list(
        range(1, len(first.candidates) + 1)
    )
    assert len(first.candidates) == 12
    # Each parameter combination has a distinct deterministic run identity.
    assert len({candidate.result.run_id for candidate in first.candidates}) == 12
    for candidate in first.candidates:
        provenance = candidate.result.assumptions["strategy_config"][
            "parameter_provenance"
        ]
        assert provenance["fast_window"] == candidate.parameters["fast_window"]
        assert provenance["slow_window"] == candidate.parameters["slow_window"]
        assert provenance["trade_size"] == candidate.parameters["trade_size"]
        assert candidate.result.assumptions["data_sha256"] == candidate.result.data_snapshot.sha256
        assert candidate.result.total_pnl == pytest.approx(
            candidate.result.final_equity - candidate.result.initial_capital
        )
