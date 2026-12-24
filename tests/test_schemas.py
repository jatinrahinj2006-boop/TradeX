from pathlib import Path

import pytest
from pydantic import ValidationError

from tradex_ai.schemas import (
    AgentOutput, AgentRole, AgentStatus, AgentTask, ResearchSynthesis,
    StrategyHypothesis, StrategyProposal,
)
from tradex_ai.schemas.export import MODELS, export

IDS = dict(run_id="run1", task_id="task1", agent_role="TECHNICAL_ANALYST")
SCOPE = dict(instrument_scope=["DEMO"], timeframe="1d")
TIME = "2026-01-01T00:00:00Z"
TASK = dict(
    **IDS, **SCOPE, objective="Check momentum", context_snapshot_id="snap1",
    time_cutoff=TIME, allowed_tools=[], constraints={}, output_schema="AgentOutput",
)
FINDING = dict(claim="RSI below threshold", evidence_refs=["obs1"], confidence=0.6)
OUTPUT = dict(
    **IDS, status="SUCCESS", summary="Review complete", findings=[FINDING],
    evidence_refs=["obs1"], assumptions=[], uncertainty=[], confidence=1,
    warnings=[], elapsed_ms=20, model_version="test", prompt_version="v1",
)
HYPOTHESIS = dict(
    **SCOPE, hypothesis_id="h1", title="Reversal", description="Test a rebound",
    proposed_logic="Compare RSI to a threshold", assumptions=[], evidence_refs=["obs1"],
    confidence=0,
)
RULE = dict(feature="RSI", operator="LESS_THAN", value=30)
EXIT = dict(feature="RSI", operator="GREATER_THAN", value=60)
GROUP = dict(operator="OR", rules=[RULE, dict(RULE, feature="RSI_7")])
PROPOSAL = dict(
    **SCOPE, strategy_id="s1", proposal_version="v1", strategy_name="Example",
    hypothesis=HYPOTHESIS, entry_conditions=dict(operator="AND", rules=[GROUP, RULE]),
    exit_conditions=EXIT, parameters={"period": 14}, position_sizing_assumptions=[],
    stop_conditions=[], risk_controls=[], evidence_refs=["obs1"], assumptions=[],
    uncertainty=[], warnings=[], critic_verdict="Needs review",
)


def test_task():
    task = AgentTask(**TASK)
    assert task.agent_role == AgentRole.TECHNICAL_ANALYST
    assert task.market_data is None and task.portfolio_information is None
    obs = dict(name="close", value=100, observed_at=TIME, instrument="DEMO")
    full = AgentTask(
        **TASK, market_data=[obs], technical_indicators=[dict(obs, name="RSI", value=29)],
        news_and_events=[dict(headline="Example", source="fixture", published_at=TIME)],
        macroeconomic_information=[dict(name="index", value=90, observed_at=TIME)],
        portfolio_information={"positions": {"DEMO": 2}},
    )
    assert AgentTask.model_validate_json(full.model_dump_json()) == full


@pytest.mark.parametrize("change", [
    {"run_id": " "}, {"agent_role": "UNKNOWN"}, {"instrument_scope": []},
    {"time_cutoff": "2026-01-01T00:00:00"}, {"allowed_tools": "all"},
    {"market_data": [{"name": "close"}]}, {"task_id": 42},
])
def test_invalid_task(change):
    with pytest.raises(ValidationError):
        AgentTask(**(TASK | change))


def test_required_field():
    with pytest.raises(ValidationError, match="objective"):
        AgentTask(**{key: value for key, value in TASK.items() if key != "objective"})


@pytest.mark.parametrize("status", list(AgentStatus))
def test_output(status):
    result = AgentOutput(**(OUTPUT | {"status": status.value}))
    assert result.findings[0].claim == FINDING["claim"]


@pytest.mark.parametrize("change", [
    {"status": "DONE"}, {"elapsed_ms": -1}, {"elapsed_ms": True},
    {"findings": [dict(FINDING, confidence=2)]},
])
def test_invalid_output(change):
    with pytest.raises(ValidationError):
        AgentOutput(**(OUTPUT | change))


@pytest.mark.parametrize("value", [-0.01, 1.01, "0.2", True, float("nan")])
def test_invalid_confidence(value):
    with pytest.raises(ValidationError, match="confidence"):
        AgentOutput(**dict(OUTPUT, confidence=value))


def test_hypothesis():
    assert StrategyHypothesis(**HYPOTHESIS).confidence == 0


def test_synthesis():
    result = ResearchSynthesis(
        synthesis_summary="One candidate", ranked_hypotheses=[HYPOTHESIS],
        supporting_findings=[FINDING], contradictory_findings=[], unresolved_conflicts=[],
        rejected_candidates=[dict(hypothesis_id="h2", reason="No evidence")],
        scoring_breakdown=[dict(hypothesis_id="h1", criterion="Coverage", score=1,
                                rationale="One observation", evidence_refs=["obs1"])],
        evidence_refs=["obs1"], warnings=[],
    )
    assert result.scoring_breakdown[0].hypothesis_id == result.ranked_hypotheses[0].hypothesis_id


def test_proposal():
    proposal = StrategyProposal(**PROPOSAL)
    assert proposal.entry_conditions.rules[0].operator == "OR"
    assert StrategyProposal.model_validate_json(proposal.model_dump_json()) == proposal


@pytest.mark.parametrize("bad", [
    "RSI < 30", dict(RULE, operator="EXEC"), dict(RULE, feature="eval(x)"),
    dict(RULE, value="run()"), dict(RULE, value=True), dict(RULE, code="run()"),
    dict(operator="AND", rules=[]), dict(operator="OR", rules=[RULE, "run()"]),
])
@pytest.mark.parametrize("field", ["entry_conditions", "exit_conditions", "stop_conditions"])
def test_invalid_conditions(field, bad):
    with pytest.raises(ValidationError, match=field):
        StrategyProposal(**(PROPOSAL | {field: [bad] if field == "stop_conditions" else bad}))


def test_published_schemas(tmp_path):
    export(tmp_path)
    published = Path(__file__).resolve().parents[1] / "docs" / "schemas"
    for model in MODELS:
        name = f"{model.__name__}.schema.json"
        assert (published / name).read_text() == (tmp_path / name).read_text()
