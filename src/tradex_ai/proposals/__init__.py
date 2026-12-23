"""API-independent proposal generation, review and JSON handoff."""

from .generator import ProposalRequest, Readiness, generate
from .review import review_proposal

__all__ = ["ProposalRequest", "Readiness", "generate", "review_proposal", "ready_json"]


def ready_json(result: Readiness) -> str:
    """Export only the nested proposal from a trusted final review result."""
    checked = Readiness.model_validate(result.model_dump(), strict=True)
    proposal = checked.proposal
    if (checked.status != "READY" or not checked.eligible_for_backtesting
            or checked.missing or checked.reasons or checked.critic_verdict != "APPROVE"
            or proposal is None or proposal.critic_verdict != "APPROVE"):
        raise ValueError("Expected a READY proposal with final approval")
    return proposal.model_dump_json(indent=2)
