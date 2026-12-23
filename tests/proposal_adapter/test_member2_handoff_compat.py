"""Cross-branch compatibility tests for Member 2's READY v1 handoff envelope."""

from __future__ import annotations

import copy
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from backtesting import BacktestConfig, run_backtest
from backtesting.data.validator import validate_market_data
from backtesting.strategy import ScheduledSignalStrategy
from proposal_adapter import (
    FixedQuantitySizing,
    ProposalRuleStrategy,
    TrustedProposalHandoff,
    UntrustedHandoffError,
    compile_proposal_to_signal_series,
    load_proposal_json,
    validate_proposal,
)

ROOT = Path(__file__).resolve().parents[2]
EXPORTED_AT = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)


def _git_show(path: str) -> str:
    return subprocess.check_output(
        ["git", "show", f"origin/ai-agents:{path}"],
        cwd=ROOT,
        text=True,
    )


def _member2_envelope() -> dict:
    return json.loads(_git_show("docs/proposal_ready.json"))


def _bridge(envelope, **overrides) -> TrustedProposalHandoff:
    kwargs = {
        "source_system": "tradex_ai",
        "exported_by": "review_proposal",
        "exported_at": EXPORTED_AT,
        "readiness_reference": "member2-ready-fixture",
    }
    kwargs.update(overrides)
    return TrustedProposalHandoff.from_ready_envelope(envelope, **kwargs)


def _canonical_closes() -> list[float]:
    return [
        100.0, 99.0, 98.0, 97.0, 96.0, 95.0, 94.0, 93.0, 92.0, 91.0,
        90.0, 89.0, 88.0, 87.0, 86.0, 85.0,
        86.0, 88.0, 91.0, 95.0, 100.0, 105.0, 110.0, 115.0,
        112.0, 109.0, 106.0, 103.0, 100.0, 97.0, 94.0, 91.0, 88.0, 85.0,
        82.0, 78.0,
    ]


def _daily_demo_frame(closes: list[float]) -> pd.DataFrame:
    arr = np.asarray(closes, dtype=float)
    return pd.DataFrame(
        {
            "timestamp": pd.date_range(
                "2024-01-01", periods=len(closes), freq="D", tz="UTC"
            ),
            "open": arr,
            "high": arr + 1.0,
            "low": np.maximum(arr - 1.0, 0.01),
            "close": arr,
            "volume": np.full(len(closes), 1000.0),
        }
    )


def test_ready_envelope_bridge_runs_scheduled_and_event_backtests():
    envelope = _member2_envelope()
    handoff = _bridge(envelope)

    assert handoff.readiness_status == "READY"
    assert handoff.is_trusted is True
    assert handoff.source_system == "tradex_ai"
    assert handoff.exported_by == "review_proposal"
    assert handoff.exported_at == EXPORTED_AT
    assert handoff.readiness_reference == "member2-ready-fixture"

    frame = _daily_demo_frame(_canonical_closes())
    validated = validate_market_data(frame, "DEMO")
    sizing = FixedQuantitySizing(1.0)
    series = compile_proposal_to_signal_series(handoff, validated, sizing)

    assert series.strategy_id == envelope["proposal"]["strategy_id"]
    assert series.parameter_provenance["handoff"]["source_system"] == "tradex_ai"
    assert series.parameter_provenance["proposal"]["critic_verdict"] == "APPROVE"

    config = BacktestConfig(initial_capital=10_000.0)
    scheduled = run_backtest(
        frame,
        ScheduledSignalStrategy(series, validate_against=validated),
        config,
        symbol="DEMO",
    )
    event = run_backtest(
        frame,
        ProposalRuleStrategy(handoff, sizing),
        config,
        symbol="DEMO",
    )

    assert scheduled.orders
    assert scheduled.executions
    assert scheduled.trades
    assert all(
        order.eligible_bar_index >= order.signal_bar_index + 1
        for order in scheduled.orders
    )
    assert scheduled.final_equity == pytest.approx(10020.0)
    assert event.final_equity == pytest.approx(scheduled.final_equity)
    assert scheduled.to_dict()["orders"] == event.to_dict()["orders"]
    assert scheduled.to_dict()["executions"] == event.to_dict()["executions"]
    assert scheduled.to_dict()["trades"] == event.to_dict()["trades"]
    assert scheduled.to_dict()["equity_curve"] == event.to_dict()["equity_curve"]


def test_raw_ready_json_payload_remains_untrusted():
    envelope = _member2_envelope()
    raw_proposal = envelope["proposal"]
    raw_json = json.dumps(raw_proposal, indent=2)

    with pytest.raises(UntrustedHandoffError, match="raw proposal JSON"):
        _bridge(raw_json)  # type: ignore[arg-type]
    with pytest.raises(UntrustedHandoffError, match="raw proposal mappings"):
        _bridge(raw_proposal)
    with pytest.raises(UntrustedHandoffError, match="raw proposal mappings"):
        _bridge({"proposal": raw_proposal})

    parsed_raw = load_proposal_json(raw_json)
    validated = validate_market_data(_daily_demo_frame(_canonical_closes()), "DEMO")
    with pytest.raises(UntrustedHandoffError):
        compile_proposal_to_signal_series(
            parsed_raw, validated, FixedQuantitySizing(1.0)  # type: ignore[arg-type]
        )


def test_bridge_rejects_non_ready_envelope_fields():
    base = _member2_envelope()
    invalid_values = [
        ("status", "DRAFT"),
        ("status", "ready"),
        ("status", None),
        ("eligible_for_backtesting", False),
        ("eligible_for_backtesting", 1),
        ("eligible_for_backtesting", "true"),
        ("eligible_for_backtesting", None),
        ("critic_verdict", "REVISE"),
        ("critic_verdict", "APPROVE "),
        ("critic_verdict", None),
        ("reasons", ["Critic requested revision"]),
        ("reasons", "[]"),
        ("reasons", ()),
        ("reasons", None),
        ("missing", ["final_review"]),
        ("missing", "[]"),
        ("missing", ()),
        ("missing", None),
    ]
    for field, value in invalid_values:
        envelope = copy.deepcopy(base)
        envelope[field] = value
        with pytest.raises(UntrustedHandoffError):
            _bridge(envelope)

    for field in (
        "status",
        "eligible_for_backtesting",
        "critic_verdict",
        "reasons",
        "missing",
    ):
        envelope = copy.deepcopy(base)
        del envelope[field]
        with pytest.raises(UntrustedHandoffError):
            _bridge(envelope)


def test_bridge_rejects_missing_or_revise_proposal_verdict():
    base = _member2_envelope()

    for bad_proposal in (
        None,
        "not-a-mapping",
        [],
        {},
        {"critic_verdict": "REVISE"},
        {"critic_verdict": None},
    ):
        envelope = copy.deepcopy(base)
        envelope["proposal"] = bad_proposal
        with pytest.raises(UntrustedHandoffError):
            _bridge(envelope)

    for bad_verdict in (None, "REVISE", "APPROVE ", ""):
        envelope = copy.deepcopy(base)
        envelope["proposal"]["critic_verdict"] = bad_verdict
        with pytest.raises(UntrustedHandoffError):
            _bridge(envelope)

    envelope = copy.deepcopy(base)
    del envelope["proposal"]["critic_verdict"]
    with pytest.raises(UntrustedHandoffError):
        _bridge(envelope)

    # Existing handoff validation remains enforced for bridge-created objects.
    with pytest.raises(UntrustedHandoffError):
        _bridge(copy.deepcopy(base), source_system=" ")
    with pytest.raises(UntrustedHandoffError):
        _bridge(copy.deepcopy(base), exported_at=datetime(2026, 1, 1, 12, 0))


def test_ready_envelope_fixture_from_origin_ai_agents_matches_canonical_example():
    origin_example_text = _git_show("examples/strategy_proposal_v1.json")
    origin_example = json.loads(origin_example_text)
    origin_ready = json.loads(_git_show("docs/proposal_ready.json"))

    local_example_path = ROOT / "examples" / "strategy_proposal_v1.json"
    local_fixture_path = (
        ROOT / "tests" / "proposal_adapter" / "fixtures" / "strategy_proposal_v1.json"
    )
    assert local_example_path.read_text(encoding="utf-8") == origin_example_text
    assert local_fixture_path.read_text(encoding="utf-8") == origin_example_text
    assert origin_ready["proposal"] == origin_example
    assert validate_proposal(origin_ready["proposal"]).timeframe == "1d"
    assert validate_proposal(origin_example).strategy_id == (
        "43dd7d47-05f4-48d7-8a85-8e63318b75c8"
    )
