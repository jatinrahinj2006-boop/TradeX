from ..agents import StrategyCriticAgent
from ..orchestration.orchestrator import records
from ..orchestration.result_collector import collect
from ..orchestration.task_builder import build_task
from ..schemas import AgentTask, ResearchSynthesis, StrategyProposal
from .generator import Readiness


async def review_proposal(seed: AgentTask, synthesis: ResearchSynthesis,
                          draft: Readiness, *, mock: bool = True, outputs=()) -> Readiness:
    """Review a private snapshot. Only the verdict can change after review."""
    if draft.proposal is None:
        return draft
    proposal = draft.proposal.model_copy(deep=True)
    critic = StrategyCriticAgent(mock=mock)
    support = records(synthesis.supporting_findings)
    objections = records(synthesis.contradictory_findings)
    findings = support + objections + seed.constraints.get("research_findings", [])
    for output in outputs:
        if output.status in ("SUCCESS", "PARTIAL"):
            for finding in records(output.findings):
                if finding not in findings:
                    findings.append(finding)
    task = build_task(seed, critic)
    task.task_id += f":final:{proposal.strategy_id}"
    task.objective = "Review the exact final proposal independently. Explain your verdict."
    task.constraints.pop("strategy_details", None)
    task.constraints.update(
        final_proposal=proposal.model_dump(mode="json", exclude={"critic_verdict"}),
        candidate_hypotheses=records([proposal.hypothesis]),
        research_findings=findings,
        supporting_findings=support, contradictory_findings=objections,
        unresolved_conflicts=synthesis.unresolved_conflicts,
        evidence_refs=sorted(set(synthesis.evidence_refs + proposal.evidence_refs)),
    )
    review = await collect(critic, task, timeout=60, retries=0)
    verdict = review.summary
    if (review.status not in ("SUCCESS", "PARTIAL")
            or verdict not in ("APPROVE", "REVISE", "REJECT")
            or (verdict == "APPROVE" and (review.status != "SUCCESS"
                or not any(f.evidence_refs for f in review.findings)))):
        return Readiness(status="NEEDS_INPUT", missing=["final_review"],
                         reasons=["Final proposal review unavailable or incomplete"])
    feedback = [f.claim for f in review.findings]
    if verdict == "REJECT":
        return Readiness(status="REJECTED", critic_verdict=verdict,
                         reasons=feedback or ["Final proposal rejected"])
    reasons = list(draft.reasons)
    if verdict == "REVISE":
        reasons.extend(feedback or ["Final critic requested revision"])
    eligible = verdict == "APPROVE" and draft.critic_verdict == "APPROVE" and not reasons
    proposal.critic_verdict = verdict
    return Readiness(status="READY" if eligible else "DRAFT",
                     eligible_for_backtesting=eligible, critic_verdict=verdict,
                     reasons=reasons, proposal=StrategyProposal.model_validate(proposal.model_dump()))
