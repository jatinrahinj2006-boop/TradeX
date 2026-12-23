from ..schemas import AgentOutput, AgentRole, AgentTask, ResearchSynthesis
from ..schemas.research_synthesis import RejectedCandidate
from .conflict_resolver import partition
from .deduplicator import unique
from .scoring import score


def available(outputs):
    return [o for o in outputs if o.status in ("SUCCESS", "PARTIAL")]


def limitations(outputs):
    notes = []
    for output in outputs:
        if output.status != "SUCCESS":
            notes.append(f"{output.task_id}: {output.status} ({output.summary})")
        notes.extend(f"{output.task_id}: {w}" for w in output.warnings + output.uncertainty)
    return unique(notes)


def synthesize(seed: AgentTask, outputs: list[AgentOutput], items, notes, weights) -> ResearchSynthesis:
    valid = available(outputs)
    support, opposition, conflicts, _, findings = partition(seed, valid)
    warnings = notes + limitations(outputs)
    critic = next((o for o in valid if o.agent_role == AgentRole.RISK_CRITIC), None)
    rejected, ranked, breakdown = [], [], []
    if not support:
        warnings.append("No explicitly supporting findings")
    if not items:
        warnings.append("No candidate hypotheses. Strategy Critic skipped.")
    reject = critic and critic.status == "SUCCESS" and critic.summary == "REJECT"
    if reject and len(items) > 1:
        warnings.append("Batch rejection cannot be attributed to individual candidates")
    for item in items:
        if not item.evidence_refs:
            warnings.append(f"{item.hypothesis_id}: no supplied evidence references")
        if reject and len(items) == 1:
            explanation = " ".join(f.claim for f in critic.findings) or "No rationale supplied"
            rejected.append(RejectedCandidate(
                hypothesis_id=item.hypothesis_id, reason=f"{critic.task_id} REJECT: {explanation}",
            ))
            continue
        total, rows = score(item, support, opposition, weights)
        ranked.append((total, item))
        breakdown.extend(rows)
    ranked.sort(key=lambda pair: (-pair[0], pair[1].hypothesis_id))
    complete = len(outputs) == 6 and all(o.status == "SUCCESS" for o in outputs)
    refs = [ref for obj in [*valid, *items, *findings] for ref in obj.evidence_refs]
    verdict = critic.summary if critic else ("unavailable" if items else "skipped")
    return ResearchSynthesis(
        synthesis_summary=(
            f"Run {seed.run_id}, snapshot {seed.context_snapshot_id}. "
            f"{'Complete' if complete else 'Incomplete'} research: {len(valid)}/6 usable outputs, "
            f"{len(ranked)} ranked, {len(rejected)} rejected, {len(conflicts)} unresolved. "
            f"Critic: {verdict}."
        ),
        ranked_hypotheses=[item for _, item in ranked], supporting_findings=support,
        contradictory_findings=opposition, unresolved_conflicts=conflicts,
        rejected_candidates=rejected, scoring_breakdown=breakdown,
        evidence_refs=unique(refs), warnings=unique(warnings),
    )
