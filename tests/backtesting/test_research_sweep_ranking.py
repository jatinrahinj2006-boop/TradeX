from __future__ import annotations

from dataclasses import replace
import random

import pytest

from backtesting import (
    BacktestConfig,
    BacktestEngine,
    CommissionConfig,
    ScheduledSignalStrategy,
    Signal,
    SignalAction,
    SlippageConfig,
    SpreadConfig,
    validate_market_data,
    run_backtest,
)
from research import (
    RankedCandidate,
    RankingCriterion,
    SmaCrossoverParams,
    SweepCandidate,
    expand_parameter_grid,
    generate_sma_crossover_signals,
    rank_candidates,
    resolve_candidate_metric,
    run_parameter_sweep,
    run_sensitivity_analysis,
    run_sma_crossover_sensitivity,
    run_sma_crossover_sweep,
)
from tests.backtesting.conftest import make_ohlcv


class ThresholdStrategy:
    """Small stateful strategy used to verify fresh-instance sweep isolation."""

    strategy_id = "threshold_sweep"
    strategy_version = "1.0"

    def __init__(self, threshold: float, quantity: float = 1.0) -> None:
        self.config = {"threshold": float(threshold), "quantity": float(quantity)}
        self.started = 0
        self.bars_seen = 0

    def on_start(self) -> None:
        self.started += 1
        self.bars_seen = 0

    def on_finish(self) -> None:
        return None

    def on_bar(self, context):
        self.bars_seen += 1
        if context.position_quantity > 0 or context.close <= self.config["threshold"]:
            return ()
        return (
            Signal(
                symbol=context.symbol,
                action=SignalAction.BUY,
                timestamp=context.timestamp,
                bar_index=context.bar_index,
                quantity=self.config["quantity"],
                reason="threshold",
            ),
        )


def _base_result():
    data = make_ohlcv([10.0, 11.0, 12.0, 11.0])
    return run_backtest(
        data,
        ThresholdStrategy(10.5, 1.0),
        BacktestConfig(initial_capital=1000.0),
        symbol="TEST",
    )


def _candidate(
    index: int,
    parameters: dict,
    *,
    sharpe: float | None = 1.0,
    total_return: float | None = 0.1,
    trade_count: int = 1,
    max_drawdown: float | None = -0.1,
):
    base = _base_result()
    metrics = replace(
        base.metrics,
        sharpe_ratio=sharpe,
        total_return=total_return,
        trade_count=trade_count,
        max_drawdown=max_drawdown,
    )
    result = replace(base, metrics=metrics)
    return SweepCandidate(
        candidate_index=index,
        parameters=parameters,
        parameter_provenance={"parameters": parameters},
        strategy_id=base.strategy_id,
        result=result,
    )


def test_expand_parameter_grid_is_deterministic_and_validated():
    combinations = expand_parameter_grid({"b": [2, 1], "a": ["x", "y"]})
    assert [dict(item) for item in combinations] == [
        {"a": "x", "b": 2},
        {"a": "x", "b": 1},
        {"a": "y", "b": 2},
        {"a": "y", "b": 1},
    ]
    assert list(combinations[0].keys()) == ["a", "b"]

    explicit = [{"b": 1, "a": 2}, {"a": 3}]
    expanded = expand_parameter_grid(explicit)
    assert [dict(item) for item in expanded] == explicit
    with pytest.raises(ValueError):
        expand_parameter_grid({})
    with pytest.raises(ValueError):
        expand_parameter_grid({"a": []})
    with pytest.raises(ValueError):
        expand_parameter_grid({"a": 1})
    with pytest.raises(ValueError):
        expand_parameter_grid({1: [1]})
    with pytest.raises(ValueError):
        expand_parameter_grid([])
    with pytest.raises(ValueError):
        expand_parameter_grid([{"": 1}])
    with pytest.raises(TypeError):
        expand_parameter_grid("not-a-grid")


def test_ranking_criterion_validates_metric_and_direction():
    assert RankingCriterion("sharpe_ratio", "max").direction == "max"
    assert RankingCriterion("max_drawdown", "lower").direction == "min"
    with pytest.raises(ValueError):
        RankingCriterion("not_a_metric")
    with pytest.raises(ValueError):
        RankingCriterion("sharpe_ratio", "sideways")
    with pytest.raises(ValueError):
        RankingCriterion("")


def test_rank_candidates_respects_direction_tie_breakers_and_missing_values():
    candidates = [
        _candidate(0, {"p": 1}, sharpe=2.0, trade_count=5),
        _candidate(1, {"p": 2}, sharpe=None, trade_count=1),
        _candidate(2, {"p": 3}, sharpe=1.0, trade_count=5),
        _candidate(3, {"p": 4}, sharpe=1.0, trade_count=2),
        _candidate(4, {"p": 5}, sharpe=-1.0, trade_count=1),
    ]
    ranked_max = rank_candidates(
        candidates,
        criteria=[RankingCriterion("sharpe_ratio", "max")],
        tie_breakers=[RankingCriterion("trade_count", "min")],
    )
    assert [entry.rank for entry in ranked_max] == [1, 2, 3, 4, 5]
    assert [entry.candidate.parameters["p"] for entry in ranked_max] == [1, 4, 3, 5, 2]
    assert ranked_max[0].criteria_values["sharpe_ratio"] == 2.0
    assert ranked_max[-1].criteria_values["sharpe_ratio"] is None

    ranked_min = rank_candidates(
        candidates,
        criteria=RankingCriterion("sharpe_ratio", "min"),
    )
    # Missing/undefined still sorts last for a min criterion.
    assert [entry.candidate.parameters["p"] for entry in ranked_min] == [5, 3, 4, 1, 2]


def test_rank_candidates_uses_multiple_criteria_and_deterministic_fallback():
    candidates = [
        _candidate(0, {"p": 2}, sharpe=1.0, total_return=0.2, max_drawdown=-0.3),
        _candidate(1, {"p": 1}, sharpe=1.0, total_return=0.2, max_drawdown=-0.1),
        _candidate(2, {"p": 0}, sharpe=1.0, total_return=0.1, max_drawdown=0.0),
    ]
    ranked = rank_candidates(
        candidates,
        criteria=[
            RankingCriterion("total_return", "max"),
            RankingCriterion("max_drawdown", "max"),
        ],
    )
    assert [entry.candidate.parameters["p"] for entry in ranked] == [1, 2, 0]

    tied = [
        _candidate(0, {"p": 3}, sharpe=1.0),
        _candidate(1, {"p": 1}, sharpe=1.0),
        _candidate(2, {"p": 2}, sharpe=1.0),
    ]
    shuffled = list(tied)
    random.Random(7).shuffle(shuffled)
    first = rank_candidates(tied, criteria=RankingCriterion("sharpe_ratio", "max"))
    second = rank_candidates(shuffled, criteria=RankingCriterion("sharpe_ratio", "max"))
    assert [entry.result.run_id for entry in first] == [
        entry.result.run_id for entry in second
    ]
    assert [entry.candidate.parameters["p"] for entry in first] == [1, 2, 3]

    assert rank_candidates([], criteria=RankingCriterion("sharpe_ratio")) == ()
    with pytest.raises(ValueError):
        rank_candidates(tied, criteria=[])
    with pytest.raises(ValueError):
        RankedCandidate(rank=0, candidate=tied[0])


def test_resolve_candidate_metric_rejects_unknown_or_nonfinite_metrics():
    candidate = _candidate(0, {"p": 1}, sharpe=float("inf"))
    assert resolve_candidate_metric(candidate, "sharpe_ratio") is None
    assert resolve_candidate_metric(candidate, "metrics.sharpe_ratio") is None
    assert resolve_candidate_metric(candidate, "final_equity") == candidate.result.final_equity
    with pytest.raises(ValueError):
        resolve_candidate_metric(candidate, "unknown")


def test_parameter_sweep_uses_fresh_isolated_strategies_and_authoritative_engine():
    data = make_ohlcv([10.0, 11.0, 12.0, 11.0, 10.0, 12.0, 13.0, 11.0])
    config = BacktestConfig(
        initial_capital=1000.0,
        commission=CommissionConfig(model="fixed", fixed_amount=1.0),
        slippage=SlippageConfig(per_share=0.02),
    )
    strategies: list[ThresholdStrategy] = []
    factory_parameter_copies: list[dict] = []

    def factory(parameters):
        factory_parameter_copies.append(parameters)
        strategy = ThresholdStrategy(
            threshold=parameters["threshold"],
            quantity=parameters["quantity"],
        )
        strategies.append(strategy)
        return strategy

    grid = {"quantity": [1.0, 2.0], "threshold": [10.5, 12.5]}
    criteria = [RankingCriterion("total_return", "max")]
    tie_breakers = [RankingCriterion("total_fees", "min")]
    result = run_parameter_sweep(
        data,
        factory,
        grid,
        config,
        symbol="TEST",
        criteria=criteria,
        tie_breakers=tie_breakers,
    )
    assert len(result.candidates) == 4
    assert len(strategies) == 4
    assert len({id(strategy) for strategy in strategies}) == 4
    assert all(strategy.started == 1 for strategy in strategies)
    assert all(strategy.bars_seen == len(data) for strategy in strategies)
    assert result.criteria == tuple(criteria)
    assert result.tie_breakers == tuple(tie_breakers)
    assert [candidate.candidate_index for candidate in result.candidates] == [0, 1, 2, 3]
    # Keys are expanded in deterministic alphabetical order: quantity then threshold.
    assert [dict(candidate.parameters) for candidate in result.candidates] == [
        {"quantity": 1.0, "threshold": 10.5},
        {"quantity": 1.0, "threshold": 12.5},
        {"quantity": 2.0, "threshold": 10.5},
        {"quantity": 2.0, "threshold": 12.5},
    ]
    # Mutating the mapping handed to the factory cannot alter stored provenance.
    factory_parameter_copies[0]["threshold"] = 999.0
    assert result.candidates[0].parameters["threshold"] == 10.5
    assert result.candidates[0].parameter_provenance["parameters"]["threshold"] == 10.5

    for candidate in result.candidates:
        independent = run_backtest(
            data,
            ThresholdStrategy(
                threshold=candidate.parameters["threshold"],
                quantity=candidate.parameters["quantity"],
            ),
            config,
            symbol="TEST",
        )
        assert candidate.result.to_dict() == independent.to_dict()
        assert candidate.result.data_snapshot.sha256 == result.data_snapshot.sha256
        assert candidate.parameter_provenance["engine_version"] == "0.2.0"
        assert candidate.parameter_provenance["validator_version"] == "1.0"
        assert candidate.result.total_pnl == pytest.approx(
            candidate.result.final_equity - candidate.result.initial_capital
        )

    primary_values = [
        resolve_candidate_metric(entry.candidate, "total_return")
        for entry in result.ranked
    ]
    assert primary_values == sorted(primary_values, reverse=True)
    assert result.best is result.ranked[0].candidate
    payload = result.to_dict()
    assert len(payload["ranking"]) == 4
    assert payload["ranking"][0]["rank"] == 1

    # Repeated sweep with fresh factory calls is byte-for-byte deterministic.
    repeated = run_parameter_sweep(
        data,
        factory,
        grid,
        config,
        symbol="TEST",
        criteria=criteria,
        tie_breakers=tie_breakers,
    )
    assert result.to_dict() == repeated.to_dict()


def test_parameter_sweep_rejects_reused_strategy_and_invalid_factories():
    data = make_ohlcv([10.0, 11.0, 12.0])
    config = BacktestConfig(initial_capital=1000.0)
    shared = ThresholdStrategy(10.5, 1.0)
    with pytest.raises(ValueError, match="fresh strategy"):
        run_parameter_sweep(
            data,
            lambda parameters: shared,
            {"threshold": [10.5, 11.5]},
            config,
            symbol="TEST",
        )
    with pytest.raises(TypeError):
        run_parameter_sweep(
            data,
            lambda parameters: "not-a-strategy",  # type: ignore[return-value]
            {"threshold": [10.5]},
            config,
            symbol="TEST",
        )
    with pytest.raises(TypeError):
        run_parameter_sweep(data, "not-callable", {"a": [1]}, config, symbol="TEST")  # type: ignore[arg-type]


def test_parameter_sweep_reuses_validated_data_safely():
    source = make_ohlcv([10.0, 11.0, 12.0, 11.0, 13.0])
    validated = validate_market_data(source, "TEST")
    config = BacktestConfig(initial_capital=1000.0)

    def factory(parameters):
        return ThresholdStrategy(parameters["threshold"], 1.0)

    first = run_parameter_sweep(
        validated,
        factory,
        {"threshold": [10.5, 12.5]},
        config,
        criteria=RankingCriterion("total_return", "max"),
    )
    source.loc[:, "close"] = 999.0
    second = run_parameter_sweep(
        validated,
        factory,
        {"threshold": [10.5, 12.5]},
        config,
        criteria=RankingCriterion("total_return", "max"),
    )
    assert first.to_dict() == second.to_dict()
    assert first.data_snapshot.sha256 == validated.snapshot.sha256
    with pytest.raises(ValueError):
        run_parameter_sweep(
            validated,
            factory,
            {"threshold": [10.5]},
            config,
            symbol="OTHER",
        )
    with pytest.raises(ValueError):
        run_parameter_sweep(
            make_ohlcv([10.0, 11.0]),
            factory,
            {"threshold": [10.5]},
            config,
        )


def test_sma_crossover_sweep_preserves_provenance_and_uses_scheduled_replay():
    data = make_ohlcv(
        [10.0, 9.0, 8.0, 11.0, 12.0, 9.0, 8.0, 10.0, 12.0, 11.0, 9.0, 12.0]
    )
    validated = validate_market_data(data, "SYNTH")
    config = BacktestConfig(
        initial_capital=5000.0,
        commission=CommissionConfig(model="fixed", fixed_amount=1.0),
        slippage=SlippageConfig(per_share=0.01),
        spread=SpreadConfig(half_spread_bps=5.0),
    )
    result = run_sma_crossover_sweep(
        validated,
        config=config,
        fast_windows=[1, 2],
        slow_windows=[2, 3],
        trade_sizes=[5.0, 10.0],
        criteria=[RankingCriterion("total_return", "max")],
        tie_breakers=[RankingCriterion("total_fees", "min")],
    )
    # (1,2), (1,3), and (2,3); (2,2) is skipped. Two sizes each.
    assert len(result.candidates) == 6
    assert [dict(candidate.parameters) for candidate in result.candidates] == [
        {"fast_window": 1, "slow_window": 2, "trade_size": 5.0},
        {"fast_window": 1, "slow_window": 2, "trade_size": 10.0},
        {"fast_window": 1, "slow_window": 3, "trade_size": 5.0},
        {"fast_window": 1, "slow_window": 3, "trade_size": 10.0},
        {"fast_window": 2, "slow_window": 3, "trade_size": 5.0},
        {"fast_window": 2, "slow_window": 3, "trade_size": 10.0},
    ]
    for candidate in result.candidates:
        assert candidate.signal_series is not None
        assert candidate.signal_series.symbol == "SYNTH"
        assert candidate.signal_series.data_sha256 == validated.snapshot.sha256
        assert candidate.parameter_provenance["signal_provenance"]["strategy_id"] == "sma_crossover"
        assert candidate.result.assumptions["strategy_class"].endswith(
            "ScheduledSignalStrategy"
        )
        assert candidate.result.assumptions["strategy_config"]["source_strategy_id"] == "sma_crossover"
        # Recompute the exact candidate via the event engine; no research accounting.
        params = SmaCrossoverParams(**candidate.parameters)
        series = generate_sma_crossover_signals(validated, params)
        direct = BacktestEngine().run_validated(
            validated,
            ScheduledSignalStrategy(series, validate_against=validated),
            config,
        )
        assert candidate.result.to_dict() == direct.to_dict()
        assert candidate.result.total_pnl == pytest.approx(
            candidate.result.final_equity - candidate.result.initial_capital
        )

    primary_values = [
        resolve_candidate_metric(entry.candidate, "total_return")
        for entry in result.ranked
    ]
    assert primary_values == sorted(primary_values, reverse=True)
    assert result.to_dict()["ranking"][0]["candidate_index"] == result.best.candidate_index
    with pytest.raises(ValueError):
        run_sma_crossover_sweep(
            validated,
            config=config,
            fast_windows=[3],
            slow_windows=[2],
        )
    with pytest.raises(ValueError):
        run_sma_crossover_sweep(
            validated,
            config=config,
            fast_windows=[],
            slow_windows=[2],
        )


def test_generic_sensitivity_analysis_computes_deltas_from_authoritative_runs():
    data = make_ohlcv([10.0, 11.0, 12.0, 11.0, 10.0, 12.0, 13.0, 11.0])
    config = BacktestConfig(initial_capital=1000.0)
    baseline = {"threshold": 11.5, "quantity": 1.0}
    variations = {"threshold": [10.0, 11.5, 12.0], "quantity": [1.0, 2.0]}

    def factory(parameters):
        return ThresholdStrategy(parameters["threshold"], parameters["quantity"])

    result = run_sensitivity_analysis(
        data,
        factory,
        baseline,
        variations,
        config,
        symbol="TEST",
        metric="total_return",
    )
    baseline_value = result.baseline_metric_value
    assert baseline_value == pytest.approx(
        result.baseline.result.metrics.total_return
    )
    # Variation keys are deterministic (quantity then threshold); baseline values
    # reuse the baseline candidate rather than re-running.
    assert [(point.parameter, point.parameter_value) for point in result.points] == [
        ("quantity", 1.0),
        ("quantity", 2.0),
        ("threshold", 10.0),
        ("threshold", 11.5),
        ("threshold", 12.0),
    ]
    assert result.points[0].candidate is result.baseline
    assert result.points[3].candidate is result.baseline
    assert result.points[0].absolute_delta == pytest.approx(0.0)
    assert result.points[3].absolute_delta == pytest.approx(0.0)
    for point in result.points:
        expected_delta = point.metric_value - baseline_value
        assert point.absolute_delta == pytest.approx(expected_delta)
        if baseline_value != 0.0:
            assert point.relative_delta == pytest.approx(
                expected_delta / abs(baseline_value)
            )
        independent = run_backtest(
            data,
            ThresholdStrategy(
                point.candidate.parameters["threshold"],
                point.candidate.parameters["quantity"],
            ),
            config,
            symbol="TEST",
        )
        assert point.candidate.result.to_dict() == independent.to_dict()

    payload = result.to_dict()
    assert payload["metric"] == "total_return"
    assert len(payload["points"]) == 5
    with pytest.raises(ValueError, match="not present"):
        run_sensitivity_analysis(
            data,
            factory,
            baseline,
            {"missing": [1.0]},
            config,
            symbol="TEST",
        )
    with pytest.raises(ValueError):
        run_sensitivity_analysis(
            data,
            factory,
            baseline,
            {},
            config,
            symbol="TEST",
            metric="unknown_metric",
        )


def test_sma_crossover_sensitivity_skips_invalid_window_orderings_and_reports_deltas():
    data = make_ohlcv([10.0, 9.0, 8.0, 11.0, 12.0, 9.0, 8.0, 10.0, 12.0, 11.0, 9.0])
    config = BacktestConfig(initial_capital=5000.0)
    baseline = SmaCrossoverParams(fast_window=1, slow_window=2, trade_size=5.0)
    result = run_sma_crossover_sensitivity(
        data,
        config=config,
        symbol="SYNTH",
        baseline=baseline,
        variations={
            "fast_window": [1, 2],
            "slow_window": [2, 3],
            "trade_size": [5.0, 10.0],
        },
        metric="total_return",
    )
    # fast_window=2 with baseline slow_window=2 is invalid and skipped.
    assert [(point.parameter, point.parameter_value) for point in result.points] == [
        ("fast_window", 1),
        ("slow_window", 2),
        ("slow_window", 3),
        ("trade_size", 5.0),
        ("trade_size", 10.0),
    ]
    assert result.points[0].candidate is result.baseline
    assert result.points[1].candidate is result.baseline
    assert result.points[3].candidate is result.baseline
    for point in result.points:
        assert point.candidate.signal_series is not None
        assert point.candidate.parameter_provenance["signal_provenance"]["fast_window"] == (
            point.candidate.parameters["fast_window"]
        )
        if point.metric_value is not None and result.baseline_metric_value is not None:
            assert point.absolute_delta == pytest.approx(
                point.metric_value - result.baseline_metric_value
            )
    assert result.baseline.result.assumptions["strategy_class"].endswith(
        "ScheduledSignalStrategy"
    )
