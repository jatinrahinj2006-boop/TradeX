"""Turn untrusted drafts into framework-owned, context-bound findings."""
from collections.abc import Mapping
from uuid import UUID, uuid5

from pydantic import ValidationError

from app.agents.base import AgentOutputError
from app.agents.evidence import canonical
from app.schemas.agents import MAX_FINDINGS, AgentFinding, AgentInput, FindingDraft

_NAMESPACE = UUID("a0886be6-717e-53a2-b458-4973ea124298")


def validate_findings(
    output: object, request: AgentInput, version: str, issued: Mapping[int, str],
) -> tuple[AgentFinding, ...]:
    if type(output) is not tuple or len(output) > MAX_FINDINGS:
        raise AgentOutputError("Invalid agent response")
    context = request.context
    upstream = {finding.finding_id for finding in request.upstream_findings}
    findings = {}
    for item in output:
        if type(item) is not FindingDraft:
            raise AgentOutputError("Expected a finding draft")
        # Check membership before hashing or serializing an unchecked nested
        # model. A fabricated reference may not even contain valid fields.
        refs = getattr(item, "evidence_refs", None)
        if type(refs) is not tuple or any(id(ref) not in issued for ref in refs):
            raise AgentOutputError("Unknown evidence")
        try:
            # model_copy and model_construct can bypass draft validation.
            draft = FindingDraft.model_validate(dict(item))
        except ValidationError:
            raise AgentOutputError("Invalid finding draft") from None
        for ref in draft.evidence_refs:
            # Require the actual issued object, even for a byte-identical copy.
            if (issued.get(id(ref)) != ref.model_dump_json() or ref.run_id != context.run_id
                    or ref.context_version != context.context_version or ref.window != context.window
                    or not context.window.range_start <= ref.available_at <= context.window.as_of):
                raise AgentOutputError("Unauthorized evidence")
        if not set(draft.related_finding_ids) <= upstream:
            raise AgentOutputError("Unknown upstream finding")
        normalized = FindingDraft(
            claim=draft.claim, confidence=draft.confidence,
            evidence_refs=tuple(sorted(draft.evidence_refs, key=lambda ref: ref.observation_digest)),
            related_finding_ids=tuple(sorted(draft.related_finding_ids)),
        )
        identity = normalized.model_dump(mode="json") | {
            "run_id": str(context.run_id), "context_version": context.context_version,
            "agent_type": request.agent_type.value, "agent_version": version,
        }
        finding_id = uuid5(_NAMESPACE, canonical(identity))
        if finding_id in findings:
            raise AgentOutputError("Duplicate finding")
        findings[finding_id] = AgentFinding(
            finding_id=finding_id, run_id=context.run_id, context_version=context.context_version,
            agent_type=request.agent_type, agent_version=version, as_of=context.window.as_of,
            **dict(normalized),
        )
    return tuple(findings[key] for key in sorted(findings))
