import asyncio

import pytest
from pydantic import ValidationError

from tradex_ai.api.app import DETAILS, SAMPLE, ResearchRequest
from tradex_ai.orchestration import ResearchOrchestrator
from tradex_ai.proposals.generator import ProposalRequest, generate
from tradex_ai.schemas import StrategyProposal


@pytest.fixture
def research(monkeypatch):
    monkeypatch.setattr("tradex_ai.providers.registry.environment", lambda: {})
    seed = ResearchRequest(**SAMPLE)
    pipeline = ResearchOrchestrator(mock=True)
    synthesis = asyncio.run(pipeline.run(seed))
    critic = pipeline.outputs["research:STRATEGY_CRITIC"]
    critic.status = "SUCCESS"
    critic.summary = "APPROVE"
    return seed, synthesis, critic, pipeline.outputs["research:RISK_RESEARCH"]


def test_approved(research):
    result = generate(*research, ProposalRequest(**DETAILS))
    # Hypothesis approval alone can no longer authorize the assembled conditions.
    assert not result.eligible_for_backtesting and result.missing == ["final_review"]
    proposal = result.proposal
    assert proposal.hypothesis.hypothesis_id == "demo"
    assert proposal.evidence_refs == ["sample"]
    assert proposal.critic_verdict == "APPROVE"
    assert proposal.risk_controls == DETAILS["risk_controls"]
    assert proposal.entry_conditions.value == 30 and proposal.exit_conditions.value == 50
    assert proposal.stop_conditions == proposal.position_sizing_assumptions == []
    assert proposal.parameters == {}
    assert StrategyProposal.model_validate_json(proposal.model_dump_json()) == proposal


@pytest.mark.parametrize("verdict,status", [("REVISE", "DRAFT"), ("REJECT", "REJECTED")])
def test_verdict(research, verdict, status):
    research[2].summary = verdict
    result = generate(*research, ProposalRequest(**DETAILS))
    assert result.status == status and not result.eligible_for_backtesting
    assert result.critic_verdict == verdict
    if verdict == "REJECT":
        assert result.proposal is None and result.reasons
    else:
        assert result.proposal.critic_verdict == verdict


@pytest.mark.parametrize("field", ["entry_conditions", "exit_conditions", "risk_controls"])
def test_missing(research, field):
    result = generate(*research, ProposalRequest(**{k: v for k, v in DETAILS.items() if k != field}))
    assert result.status == "NEEDS_INPUT" and result.missing == [field]
    assert not result.eligible_for_backtesting and result.proposal is None


@pytest.mark.parametrize("field,value", [
    ("entry_conditions", "eval(code)"), ("exit_conditions", {"feature": "RSI"}),
    ("risk_controls", [" "]), ("risk_controls", [1]),
])
def test_invalid_details(field, value):
    with pytest.raises(ValidationError):
        ProposalRequest(**(DETAILS | {field: value}))


def test_source_controls_and_context(research):
    from tradex_ai.schemas import ResearchFinding

    seed, _, _, risk = research
    seed.constraints["strategy_details"] = {"demo": {
        "entry_conditions": {"operator": "AND", "rules": [
            DETAILS["entry_conditions"], dict(DETAILS["entry_conditions"], feature="other"),
        ]},
        "exit_conditions": DETAILS["exit_conditions"],
    }}
    risk.findings = [ResearchFinding(claim=c, evidence_refs=["ref"], confidence=0.5)
                     for c in ["Control: Limit exposure", "High volatility"]]
    proposal = generate(*research, ProposalRequest(hypothesis_id="demo")).proposal
    assert proposal.risk_controls == ["Limit exposure"]
    assert "Risk observation: High volatility" in proposal.warnings
    assert "ref" in proposal.evidence_refs and proposal.entry_conditions.operator == "AND"


@pytest.mark.parametrize("case", ["missing", "failed", "partial", "unrelated", "batch"])
def test_no_implied_approval(research, case):
    seed, synthesis, critic, risk = research
    if case == "missing":
        critic = None
    elif case == "batch":
        synthesis.ranked_hypotheses.append(synthesis.ranked_hypotheses[0].model_copy(
            update={"hypothesis_id": "other"}))
    elif case == "unrelated":
        critic.run_id = "other"
    else:
        critic.status = case.upper()
    result = generate(seed, synthesis, critic, risk, ProposalRequest(**DETAILS))
    assert not result.eligible_for_backtesting
