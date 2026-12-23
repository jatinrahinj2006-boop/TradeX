from typing import Literal
from uuid import uuid4

from pydantic import Field, StrictBool

from ..schemas import AgentOutput, AgentRole, AgentTask, ResearchSynthesis, StrategyProposal
from ..schemas.common import Contract, Number, Text
from ..schemas.strategy_proposal import Condition
from ..synthesis.deduplicator import unique


class ProposalRequest(Contract):
    hypothesis_id: Text
    entry_conditions: Condition | None = None
    exit_conditions: Condition | None = None
    parameters: dict[Text, Number | StrictBool | Text] | None = None
    position_sizing_assumptions: list[Text] | None = None
    stop_conditions: list[Condition] | None = None
    risk_controls: list[Text] | None = None


class Readiness(Contract):
    status: Literal["READY", "DRAFT", "REJECTED", "NEEDS_INPUT"]
    eligible_for_backtesting: bool = False
    critic_verdict: Literal["APPROVE", "REVISE", "REJECT"] | None = None
    reasons: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    proposal: StrategyProposal | None = None


def generate(seed: AgentTask, synthesis: ResearchSynthesis, critic: AgentOutput | None,
             risk: AgentOutput | None, request: ProposalRequest) -> Readiness:
    """Assemble an ineligible candidate. Only final review may issue READY."""
    hid = request.hypothesis_id
    item = next((h for h in synthesis.ranked_hypotheses if h.hypothesis_id == hid), None)
    rejected = [r.reason for r in synthesis.rejected_candidates if r.hypothesis_id == hid]
    if not item and not rejected:
        raise LookupError("Unknown hypothesis")
    verdict = None
    if (critic and critic.agent_role == AgentRole.RISK_CRITIC and critic.run_id == seed.run_id
            and critic.status in ("SUCCESS", "PARTIAL")
            and critic.summary in ("APPROVE", "REVISE", "REJECT")):
        verdict = critic.summary
    if rejected or verdict == "REJECT":
        reasons = rejected or [f.claim for f in critic.findings] or ["Critic rejected the research"]
        return Readiness(status="REJECTED", critic_verdict=verdict, reasons=reasons)

    details = seed.constraints.get("strategy_details", {}).get(hid, {})
    rules = ProposalRequest.model_validate({
        **details, **request.model_dump(exclude_none=True),
    })
    observations, controls, risk_refs = [], [], []
    if (risk and risk.agent_role == AgentRole.MACRO_ANALYST and risk.run_id == seed.run_id
            and risk.status in ("SUCCESS", "PARTIAL")):
        for finding in risk.findings:
            if finding.claim.lower().startswith("control:") and finding.claim[8:].strip():
                controls.append(finding.claim[8:].strip())
            else:
                observations.append("Risk observation: " + finding.claim)
            risk_refs.extend(finding.evidence_refs)
        risk_refs.extend(risk.evidence_refs)
    controls = unique(controls + (rules.risk_controls or []))
    missing = [name for name in ("entry_conditions", "exit_conditions") if not getattr(rules, name)]
    if not controls:
        missing.append("risk_controls")
    if not verdict:
        missing.append("critic_verdict")
    if missing:
        return Readiness(status="NEEDS_INPUT", missing=missing, critic_verdict=verdict)

    reasons = []
    if verdict == "REVISE":
        reasons.append("Critic requested revision")
    if critic.status != "SUCCESS":
        reasons.append("Critic review incomplete")
    if len(synthesis.ranked_hypotheses) != 1:
        reasons.append("Batch verdict requires individual review")
    if set(item.instrument_scope) != set(seed.instrument_scope) or item.timeframe != seed.timeframe:
        reasons.append("Scope or timeframe differs from the research task")
    supporting = [f for f in synthesis.supporting_findings
                  if set(item.evidence_refs).intersection(f.evidence_refs)]
    refs = unique(item.evidence_refs + [r for f in supporting for r in f.evidence_refs] + risk_refs)
    warnings = synthesis.warnings + observations + synthesis.unresolved_conflicts
    if not observations:
        warnings.append("No risk observations supplied")
    if not rules.position_sizing_assumptions:
        warnings.append("Position sizing unspecified")
    proposal = StrategyProposal(
        strategy_id=str(uuid4()), proposal_version="v1", strategy_name=item.title,
        hypothesis=item, instrument_scope=item.instrument_scope, timeframe=item.timeframe,
        entry_conditions=rules.entry_conditions, exit_conditions=rules.exit_conditions,
        parameters=rules.parameters or {}, stop_conditions=rules.stop_conditions or [],
        position_sizing_assumptions=rules.position_sizing_assumptions or [],
        risk_controls=controls, evidence_refs=refs, assumptions=item.assumptions,
        uncertainty=unique(critic.uncertainty + (risk.uncertainty if risk else [])),
        warnings=unique(warnings + reasons), critic_verdict=verdict,
    )
    return Readiness(status="DRAFT" if reasons else "NEEDS_INPUT",
                     missing=["final_review"], critic_verdict=verdict,
                     proposal=proposal, reasons=reasons)
