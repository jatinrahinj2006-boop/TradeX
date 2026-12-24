"""Comprehensive tests for the StrategyProposal v1 → Backtesting adapter."""

from __future__ import annotations

import copy
import json
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from backtesting import (
    BacktestConfig,
    CommissionConfig,
    SlippageConfig,
    run_backtest,
)
from backtesting.data.validator import validate_market_data
from backtesting.exceptions import SignalPlanError
from backtesting.models import SignalAction
from backtesting.strategy import ScheduledSignalStrategy
from proposal_adapter import (
    FeatureRegistry,
    FeatureRegistryError,
    FixedQuantitySizing,
    ProposalRuleStrategy,
    ProposalValidationError,
    RuleCompilationError,
    SizingConfigurationError,
    TrustedProposalHandoff,
    UntrustedHandoffError,
    compile_condition,
    compile_proposal_to_signal_series,
    load_proposal_json,
    parse_timeframe_seconds,
    simple_return,
    validate_proposal,
)
from research.indicators import rsi as wilder_rsi

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "strategy_proposal_v1.json"


def _load_fixture() -> dict:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def _make_handoff(proposal: dict | None = None, **overrides) -> TrustedProposalHandoff:
    kwargs = {
        "proposal": _load_fixture() if proposal is None else proposal,
        "readiness_status": "READY",
        "source_system": "tradex_ai_test_suite",
        "exported_by": "test_runner",
        "exported_at": datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc),
        "is_trusted": True,
        "readiness_reference": "readiness-ref-001",
    }
    kwargs.update(overrides)
    return TrustedProposalHandoff(**kwargs)


def _make_ohlcv(closes: list[float], *, symbol: str = "DEMO") -> pd.DataFrame:
    n = len(closes)
    arr = np.asarray(closes, dtype=float)
    return pd.DataFrame(
        {
            "timestamp": pd.date_range("2024-01-01", periods=n, freq="D", tz="UTC"),
            "open": arr,
            "high": arr + 1.0,
            "low": np.maximum(arr - 1.0, 0.01),
            "close": arr,
            "volume": np.full(n, 1000.0),
        }
    )


def _validated(closes: list[float], *, symbol: str = "DEMO"):
    return validate_market_data(_make_ohlcv(closes, symbol=symbol), symbol)


def _reversal_series() -> list[float]:
    # Drops steadily so RSI < 30 triggers entry, rebounds to trigger RSI > 50 exit,
    # then drops again and hits a <= -3% single-bar return stop while long.
    return [
        100.0, 99.0, 98.0, 97.0, 96.0, 95.0, 94.0, 93.0, 92.0, 91.0,
        90.0, 89.0, 88.0, 87.0, 86.0, 85.0,  # RSI(14) == 0.0 -> BUY on bar 14
        86.0, 88.0, 91.0, 95.0, 100.0, 105.0, 110.0, 115.0,  # rebounds -> SELL exit
        112.0, 109.0, 106.0, 103.0, 100.0, 97.0, 94.0, 91.0, 88.0, 85.0,
        82.0, 78.0,  # sharp drop -> stop condition check
    ]


# ---------------------------------------------------------------------------
# 1. Proposal validation & trusted handoff provenance
# ---------------------------------------------------------------------------


def test_canonical_v1_proposal_validates():
    proposal = validate_proposal(_load_fixture())
    assert proposal.proposal_version == "v1"
    assert proposal.strategy_id == "43dd7d47-05f4-48d7-8a85-8e63318b75c8"
    assert proposal.instrument_scope == ("DEMO",)
    assert proposal.timeframe == "1d"
    assert set(proposal.feature_definitions) == {"RSI", "RET"}
    assert proposal.max_warmup_bars == 14


def test_load_proposal_json_from_path_and_string():
    from_path = load_proposal_json(FIXTURE_PATH)
    from_str = load_proposal_json(FIXTURE_PATH.read_text(encoding="utf-8"))
    assert from_path == from_str
    with pytest.raises(ProposalValidationError):
        load_proposal_json("{not json")


def test_unsupported_proposal_version_rejected():
    raw = _load_fixture()
    raw["proposal_version"] = "v2"
    with pytest.raises(ProposalValidationError, match="proposal_version"):
        validate_proposal(raw)


def test_missing_required_field_and_extra_field_rejected():
    raw = _load_fixture()
    del raw["critic_verdict"]
    with pytest.raises(ProposalValidationError, match="missing required"):
        validate_proposal(raw)

    raw2 = _load_fixture()
    raw2["unknown_extra"] = 123
    with pytest.raises(ProposalValidationError, match="unexpected field"):
        validate_proposal(raw2)


def test_untrusted_and_standalone_handoffs_rejected():
    raw = _load_fixture()
    data = _validated([100.0] * 20)
    sizing = FixedQuantitySizing(1.0)

    # Raw dict standalone JSON is NOT accepted directly.
    with pytest.raises(UntrustedHandoffError):
        compile_proposal_to_signal_series(raw, data, sizing)  # type: ignore[arg-type]

    # Untrusted flag rejected.
    with pytest.raises(UntrustedHandoffError):
        _make_handoff(is_trusted=False)

    # Non-READY status rejected.
    with pytest.raises(UntrustedHandoffError):
        _make_handoff(readiness_status="DRAFT")

    # Naive timestamp rejected.
    with pytest.raises(UntrustedHandoffError):
        _make_handoff(exported_at=datetime(2026, 1, 1, 12, 0))


def test_unsupported_feature_metadata_rejected():
    cases = [
        ("feature.RSI.indicator", "RSI_SMA"),
        ("feature.RSI.source", "open"),
        ("feature.RSI.unit", "ratio"),
        ("feature.RSI.lookback_bars", 14.5),
        ("feature.RSI.lookback_bars", 0),
        ("feature.RSI.lookback_bars", True),
        ("feature.RET.lookback_bars", 2.0),
        ("feature.MACD.indicator", "MACD"),
    ]
    for key, bad_value in cases:
        raw = _load_fixture()
        raw["parameters"][key] = bad_value
        with pytest.raises(FeatureRegistryError):
            validate_proposal(raw)


def test_missing_feature_metadata_rejected():
    raw = _load_fixture()
    del raw["parameters"]["feature.RSI.unit"]
    with pytest.raises(FeatureRegistryError, match="missing required metadata"):
        validate_proposal(raw)


def test_non_finite_parameter_and_threshold_rejected():
    raw = _load_fixture()
    raw["parameters"]["custom_nan"] = float("nan")
    with pytest.raises(ProposalValidationError, match="finite"):
        validate_proposal(raw)

    raw2 = _load_fixture()
    raw2["entry_conditions"]["value"] = float("inf")
    with pytest.raises(RuleCompilationError, match="finite"):
        validate_proposal(raw2)


def test_malformed_and_unsupported_rule_trees_rejected():
    known = {"RSI", "RET"}
    with pytest.raises(RuleCompilationError, match="unsupported operator"):
        compile_condition({"feature": "RSI", "operator": "CROSS_ABOVE", "value": 30}, known_features=known)
    with pytest.raises(RuleCompilationError, match="unknown"):
        compile_condition({"feature": "ATR", "operator": "LESS_THAN", "value": 2}, known_features=known)
    with pytest.raises(RuleCompilationError, match="at least 2"):
        compile_condition({"operator": "AND", "rules": [{"feature": "RSI", "operator": "LESS_THAN", "value": 30}]}, known_features=known)
    with pytest.raises(RuleCompilationError, match="finite"):
        compile_condition({"feature": "RSI", "operator": "EQUAL", "value": True}, known_features=known)


def test_sizing_configuration_is_explicit_and_validated():
    for bad in (0, -1, float("nan"), float("inf"), True, "1"):
        with pytest.raises(SizingConfigurationError):
            FixedQuantitySizing(bad)  # type: ignore[arg-type]

    sizing = FixedQuantitySizing(1)
    assert sizing.quantity == 1.0


# ---------------------------------------------------------------------------
# 2. Feature registry & causal calculations
# ---------------------------------------------------------------------------


def test_rsi_matches_research_wilder_implementation():
    closes = np.array(_reversal_series(), dtype=float)
    reg = FeatureRegistry()
    defs = reg.parse_definitions(_load_fixture()["parameters"])
    actual = reg.compute(defs["RSI"], closes)
    expected = wilder_rsi(closes, window=14)
    np.testing.assert_allclose(actual, expected, equal_nan=True)
    assert np.isnan(actual[:14]).all()
    assert not math.isnan(actual[14])


def test_simple_return_formula_and_edge_cases():
    closes = np.array([100.0, 105.0, 99.75, 99.75], dtype=float)
    ret = simple_return(closes, lookback=1)
    assert math.isnan(ret[0])
    assert ret[1] == pytest.approx(0.05)
    assert ret[2] == pytest.approx(99.75 / 105.0 - 1.0)
    assert ret[3] == pytest.approx(0.0)

    # Flat prices: RSI == 50 after warm-up, RET == 0 after bar 0.
    flat = np.full(20, 100.0)
    reg = FeatureRegistry()
    defs = reg.parse_definitions(_load_fixture()["parameters"])
    flat_rsi = reg.compute(defs["RSI"], flat)
    flat_ret = reg.compute(defs["RET"], flat)
    assert np.isnan(flat_rsi[:14]).all()
    np.testing.assert_allclose(flat_rsi[14:], 50.0)
    assert math.isnan(flat_ret[0])
    np.testing.assert_allclose(flat_ret[1:], 0.0)

    # Monotonic rising / falling prices.
    rising = np.linspace(100.0, 120.0, 20)
    falling = np.linspace(120.0, 100.0, 20)
    assert np.all(reg.compute(defs["RSI"], rising)[14:] == 100.0)
    assert np.all(reg.compute(defs["RSI"], falling)[14:] == 0.0)
    assert np.all(reg.compute(defs["RET"], rising)[1:] > 0.0)
    assert np.all(reg.compute(defs["RET"], falling)[1:] < 0.0)


def test_nan_and_non_finite_feature_inputs_rejected():
    reg = FeatureRegistry()
    defs = reg.parse_definitions(_load_fixture()["parameters"])
    with pytest.raises(FeatureRegistryError, match="non-finite"):
        reg.compute(defs["RSI"], np.array([100.0, np.nan, 101.0]))
    with pytest.raises(FeatureRegistryError, match="non-finite"):
        simple_return(np.array([100.0, np.inf, 101.0]))
    with pytest.raises(FeatureRegistryError, match="strictly positive"):
        simple_return(np.array([0.0, 10.0]))


def test_features_are_strictly_causal_no_lookahead():
    base = np.array(_reversal_series(), dtype=float)
    perturbed = base.copy()
    perturbed[20:] = perturbed[20:] * 2.5

    reg = FeatureRegistry()
    defs = reg.parse_definitions(_load_fixture()["parameters"])
    for fid in ("RSI", "RET"):
        a = reg.compute(defs[fid], base)
        b = reg.compute(defs[fid], perturbed)
        np.testing.assert_allclose(a[:20], b[:20], equal_nan=True)


# ---------------------------------------------------------------------------
# 3. Rule compiler & evaluator (all 6 ops, nested AND/OR, level-triggered)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "op,value,threshold,expected",
    [
        ("LESS_THAN", 29.9, 30.0, True),
        ("LESS_THAN", 30.0, 30.0, False),
        ("LESS_THAN_OR_EQUAL", 30.0, 30.0, True),
        ("GREATER_THAN", 50.1, 50.0, True),
        ("GREATER_THAN", 50.0, 50.0, False),
        ("GREATER_THAN_OR_EQUAL", 50.0, 50.0, True),
        ("EQUAL", 50.0, 50.0, True),
        ("EQUAL", 49.9, 50.0, False),
        ("NOT_EQUAL", 49.9, 50.0, True),
        ("NOT_EQUAL", 50.0, 50.0, False),
    ],
)
def test_all_six_operators_and_warmup_nan_policy(op, value, threshold, expected):
    rule = compile_condition(
        {"feature": "RSI", "operator": op, "value": threshold},
        known_features={"RSI"},
    )
    assert rule.evaluate({"RSI": value}) is expected
    # Warm-up NaN never triggers any condition.
    assert rule.evaluate({"RSI": float("nan")}) is False


def test_nested_and_or_same_bar_evaluation():
    rule = compile_condition(
        {
            "operator": "AND",
            "rules": [
                {"feature": "RSI", "operator": "LESS_THAN", "value": 30.0},
                {
                    "operator": "OR",
                    "rules": [
                        {"feature": "RET", "operator": "LESS_THAN_OR_EQUAL", "value": -0.02},
                        {"feature": "RSI", "operator": "LESS_THAN", "value": 15.0},
                    ],
                },
            ],
        },
        known_features={"RSI", "RET"},
    )
    assert rule.evaluate({"RSI": 25.0, "RET": -0.03}) is True
    assert rule.evaluate({"RSI": 10.0, "RET": 0.01}) is True
    assert rule.evaluate({"RSI": 25.0, "RET": -0.01}) is False
    # NaN in RET still allows OR branch with RSI < 15 to fire.
    assert rule.evaluate({"RSI": 10.0, "RET": float("nan")}) is True


def test_level_triggered_no_implicit_crossover():
    # Falling sequence keeps RSI < 30 across multiple consecutive bars;
    # the very first warmed-up bar (bar 14) must immediately emit BUY (no crossover wait).
    closes = [100.0 - i for i in range(18)]
    data = _validated(closes)
    series = compile_proposal_to_signal_series(
        _make_handoff(), data, FixedQuantitySizing(1.0)
    )
    assert all(p.action is SignalAction.HOLD for p in series.signals[:14])
    assert series.signals[14].action is SignalAction.BUY
    assert series.signals[14].quantity == 1.0
    # No pyramiding on bars 15..17 while already long.
    assert all(p.action is SignalAction.HOLD for p in series.signals[15:])


# ---------------------------------------------------------------------------
# 4. Position logic, stop precedence, execution integration & safeguards
# ---------------------------------------------------------------------------


def test_stop_takes_precedence_over_exit():
    raw = _load_fixture()
    # Both stop (RET <= -0.03) and exit (RSI > 50) configured; build a bar
    # where RSI > 50 AND single-bar drop is >= 3%.
    raw["exit_conditions"] = {"feature": "RSI", "operator": "GREATER_THAN", "value": 0.0}
    raw["stop_conditions"] = [
        {"feature": "RET", "operator": "LESS_THAN_OR_EQUAL", "value": -0.03}
    ]
    closes = [
        100.0, 99.0, 98.0, 97.0, 96.0, 95.0, 94.0, 93.0, 92.0, 91.0,
        90.0, 89.0, 88.0, 87.0, 86.0,  # bar 14: RSI == 0 -> BUY
        95.0,  # bar 15: big jump so RSI > 0
        90.0,  # bar 16: drop ~-5.26% AND RSI still > 0 -> stop beats exit
    ]
    data = _validated(closes)
    series = compile_proposal_to_signal_series(
        _make_handoff(raw), data, FixedQuantitySizing(1.0)
    )
    assert series.signals[14].action is SignalAction.BUY
    # Bar 15 exits normally (exit_condition) because RET is positive.
    assert series.signals[15].action is SignalAction.SELL
    assert series.signals[15].reason == "exit_condition"

    # Now make entry true on bar 14, hold on bar 15 (exit false), and stop+exit on bar 16.
    raw2 = copy.deepcopy(raw)
    raw2["exit_conditions"] = {"feature": "RSI", "operator": "GREATER_THAN", "value": 40.0}
    closes2 = [
        100.0, 99.0, 98.0, 97.0, 96.0, 95.0, 94.0, 93.0, 92.0, 91.0,
        90.0, 89.0, 88.0, 87.0, 86.0,  # bar 14: RSI=0 -> BUY
        86.0,  # bar 15: flat, RSI=0 -> HOLD
        100.0,  # bar 16: jumps -> exit true (RSI>40) but RET>0
    ]
    # Better: verify exact stop precedence directly via a sharp drop from elevated RSI.
    raw3 = _load_fixture()
    raw3["entry_conditions"] = {"feature": "RSI", "operator": "GREATER_THAN", "value": 60.0}
    raw3["exit_conditions"] = {"feature": "RSI", "operator": "GREATER_THAN", "value": 40.0}
    raw3["stop_conditions"] = [
        {"feature": "RET", "operator": "LESS_THAN_OR_EQUAL", "value": -0.03}
    ]
    closes3 = [100.0 + i * 2.0 for i in range(15)] + [128.0 * 0.94]  # bar 15: RET=-6%, RSI still > 40
    data3 = _validated(closes3)
    series3 = compile_proposal_to_signal_series(
        _make_handoff(raw3), data3, FixedQuantitySizing(1.0)
    )
    assert series3.signals[14].action is SignalAction.BUY
    assert series3.signals[15].action is SignalAction.SELL
    assert series3.signals[15].reason == "stop_condition[0]"


def test_signal_execution_timing_determinism_and_provenance():
    closes = _reversal_series()
    data = _validated(closes)
    handoff = _make_handoff()
    sizing = FixedQuantitySizing(1.0)

    series_a = compile_proposal_to_signal_series(handoff, data, sizing)
    series_b = compile_proposal_to_signal_series(handoff, data, sizing)
    assert series_a.to_dict() == series_b.to_dict()
    assert series_a.data_sha256 == data.snapshot.sha256
    assert series_a.bar_count == len(closes)
    assert series_a.parameter_provenance["proposal"]["proposal_id"] == _load_fixture()["strategy_id"]
    assert series_a.parameter_provenance["sizing"] == {"model": "fixed_quantity", "quantity": 1.0}
    assert series_a.parameter_provenance["signal_semantics"]["execution_boundary"] == "next_bar_open"

    config = BacktestConfig(
        initial_capital=10_000.0,
        commission=CommissionConfig(model="fixed", fixed_amount=1.0),
        slippage=SlippageConfig(per_share=0.05),
    )
    strat_a = ScheduledSignalStrategy(series_a, validate_against=data)
    strat_b = ProposalRuleStrategy(handoff, sizing)
    res_a = run_backtest(_make_ohlcv(closes), strat_a, config, symbol="DEMO")
    res_b = run_backtest(_make_ohlcv(closes), strat_b, config, symbol="DEMO")

    # Every order executes strictly after its signal bar (next bar open).
    for order in res_a.orders:
        assert order.eligible_bar_index >= order.signal_bar_index + 1
    for order in res_b.orders:
        assert order.eligible_bar_index >= order.signal_bar_index + 1

    # When all orders fill, ScheduledSignalStrategy and ProposalRuleStrategy match exactly.
    assert res_a.final_equity == pytest.approx(res_b.final_equity)
    assert len(res_a.trades) == len(res_b.trades)
    assert res_a.metrics.total_return == pytest.approx(res_b.metrics.total_return)


def test_event_driven_strategy_handles_rejected_buy_using_actual_position():
    # Insufficient capital causes the first BUY to be rejected at bar 15 open.
    # ProposalRuleStrategy inspects actual context.position_quantity == 0 and
    # remains free to emit BUY on subsequent valid bars instead of locking up.
    closes = [100.0 - i for i in range(18)]  # RSI stays < 30 on bars 14..17
    handoff = _make_handoff()
    sizing = FixedQuantitySizing(1.0)
    config = BacktestConfig(
        initial_capital=10.0,  # too small to buy ~86$ asset -> BUY rejected
        commission=CommissionConfig(model="fixed", fixed_amount=1.0),
    )
    res_event = run_backtest(
        _make_ohlcv(closes), ProposalRuleStrategy(handoff, sizing), config, symbol="DEMO"
    )
    res_sched = run_backtest(
        _make_ohlcv(closes),
        ScheduledSignalStrategy(
            compile_proposal_to_signal_series(handoff, _validated(closes), sizing)
        ),
        config,
        symbol="DEMO",
    )
    assert len(res_event.executions) == 0
    assert len(res_sched.executions) == 0
    # Event-driven strategy sees actual flat position and retries BUY on bars 14, 15, 16, 17.
    assert len(res_event.orders) == 4
    # ScheduledSignalStrategy locked its _long_intent flag after the first rejected BUY.
    assert len(res_sched.orders) == 1
    assert any(w.code == "ORDER_REJECTED" for w in res_event.warnings)


def test_instrument_scope_mismatch_and_data_alignment_rejected():
    data = _validated([100.0] * 20, symbol="OTHER")
    with pytest.raises(ProposalValidationError, match="instrument_scope"):
        compile_proposal_to_signal_series(_make_handoff(), data, FixedQuantitySizing(1.0))

    demo_data = _validated([100.0] * 20, symbol="DEMO")
    series = compile_proposal_to_signal_series(
        _make_handoff(), demo_data, FixedQuantitySizing(1.0)
    )
    modified = _validated([101.0] * 20, symbol="DEMO")
    with pytest.raises(SignalPlanError, match="sha256"):
        series.validate_against(modified)


# ---------------------------------------------------------------------------
# 5. Timeframe, provenance, immutability, and documentation fixture coverage
# ---------------------------------------------------------------------------


def test_timeframe_parser_and_dataset_interval_alignment():
    assert parse_timeframe_seconds("15m") == 900.0
    assert parse_timeframe_seconds("4h") == 14_400.0
    assert parse_timeframe_seconds("1d") == 86_400.0
    assert parse_timeframe_seconds("1D") == 86_400.0
    assert parse_timeframe_seconds("daily") == 86_400.0
    assert parse_timeframe_seconds("1w") == 604_800.0
    assert parse_timeframe_seconds("1h30m") == 5_400.0

    for bad in ("", "0d", "not-a-timeframe", "1x", "1d/2"):
        with pytest.raises(ProposalValidationError, match="timeframe"):
            parse_timeframe_seconds(bad)

    raw = _load_fixture()
    raw["timeframe"] = "1h"
    raw["hypothesis"]["timeframe"] = "1h"
    handoff = _make_handoff(raw)
    data = _validated(_reversal_series())
    with pytest.raises(ProposalValidationError, match="bar interval"):
        compile_proposal_to_signal_series(handoff, data, FixedQuantitySizing(1.0))

    config = BacktestConfig(initial_capital=10_000.0)
    with pytest.raises(ProposalValidationError, match="bar interval"):
        run_backtest(
            _make_ohlcv(_reversal_series()),
            ProposalRuleStrategy(handoff, FixedQuantitySizing(1.0)),
            config,
            symbol="DEMO",
        )


def test_hypothesis_consistency_and_hyperparameter_validation():
    raw = _load_fixture()
    raw["hypothesis"]["instrument_scope"] = ["OTHER"]
    with pytest.raises(ProposalValidationError, match="hypothesis.instrument_scope"):
        validate_proposal(raw)

    raw2 = _load_fixture()
    raw2["hypothesis"]["timeframe"] = "1h"
    with pytest.raises(ProposalValidationError, match="hypothesis.timeframe"):
        validate_proposal(raw2)

    for bad_confidence in (float("nan"), float("inf"), 1.1, -0.1, True, "0.3"):
        raw3 = _load_fixture()
        raw3["hypothesis"]["confidence"] = bad_confidence
        with pytest.raises(ProposalValidationError, match="confidence"):
            validate_proposal(raw3)


def test_provenance_is_complete_and_immutable():
    handoff = _make_handoff()
    with pytest.raises(TypeError):
        handoff.proposal["strategy_id"] = "mutated"  # type: ignore[index]
    with pytest.raises(TypeError):
        handoff.proposal["hypothesis"]["title"] = "mutated"  # type: ignore[index]

    data = _validated(_reversal_series())
    series = compile_proposal_to_signal_series(
        handoff, data, FixedQuantitySizing(1.0)
    )
    proposal_provenance = series.parameter_provenance["proposal"]
    assert proposal_provenance["hypothesis"]["title"] == "Synthetic reversal"
    assert proposal_provenance["parameters"]["feature.RSI.lookback_bars"] == 14.0
    assert list(proposal_provenance["evidence_refs"]) == ["sample"]
    assert list(proposal_provenance["assumptions"]) == [
        "Evaluate after each completed daily bar."
    ]
    assert list(proposal_provenance["uncertainty"]) == [
        "Sensitivity to costs is unknown."
    ]
    assert list(proposal_provenance["warnings"]) == [
        "Integration fixture with simulated approvals and no empirical evidence."
    ]
    with pytest.raises(TypeError):
        series.parameter_provenance["sizing"]["quantity"] = 99.0  # type: ignore[index]


def test_include_hold_false_is_actionable_only_and_replay_matches_event_adapter():
    closes = _reversal_series()
    data = _validated(closes)
    handoff = _make_handoff()
    sizing = FixedQuantitySizing(1.0)
    series = compile_proposal_to_signal_series(
        handoff, data, sizing, include_hold=False
    )
    assert series.signals
    assert all(plan.action is not SignalAction.HOLD for plan in series.signals)

    config = BacktestConfig(initial_capital=10_000.0)
    scheduled = run_backtest(
        _make_ohlcv(closes),
        ScheduledSignalStrategy(series, validate_against=data),
        config,
        symbol="DEMO",
    )
    event = run_backtest(
        _make_ohlcv(closes),
        ProposalRuleStrategy(handoff, sizing),
        config,
        symbol="DEMO",
    )
    assert scheduled.to_dict()["orders"] == event.to_dict()["orders"]
    assert scheduled.to_dict()["executions"] == event.to_dict()["executions"]
    assert scheduled.to_dict()["trades"] == event.to_dict()["trades"]
    assert scheduled.to_dict()["equity_curve"] == event.to_dict()["equity_curve"]


def test_event_adapter_runs_are_deterministic():
    closes = _reversal_series()
    handoff = _make_handoff()
    sizing = FixedQuantitySizing(1.0)
    config = BacktestConfig(initial_capital=10_000.0)
    first = run_backtest(
        _make_ohlcv(closes),
        ProposalRuleStrategy(handoff, sizing),
        config,
        symbol="DEMO",
    )
    second = run_backtest(
        _make_ohlcv(closes),
        ProposalRuleStrategy(handoff, sizing),
        config,
        symbol="DEMO",
    )
    assert first.run_id == second.run_id
    assert first.to_dict() == second.to_dict()


def test_documented_example_proposal_file_matches_fixture():
    example_path = Path(__file__).resolve().parents[2] / "examples" / "strategy_proposal_v1.json"
    assert example_path.is_file()
    assert load_proposal_json(example_path) == _load_fixture()
    with pytest.raises(ProposalValidationError):
        load_proposal_json("{bad")
