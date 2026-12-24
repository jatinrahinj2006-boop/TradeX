import re

from ..schemas import AgentRole, ResearchFinding

OPPOSITION = re.compile(
    r"^contradiction:|\b(contradict\w*|unsuitable|insufficient|unsupported|"
    r"unfavorable|unfavourable|incompatible|no support|weak signal|"
    r"(?:high|elevated|significant|excessive|material) risk)\b", re.I,
)


def partition(seed, outputs):
    support, opposition, conflicts, risks = [], [], [], []
    sources = [(seed.task_id, None, ResearchFinding.model_validate(item))
               for item in seed.constraints.get("research_findings", [])]
    for output in outputs:
        sources.extend((output.task_id, output.agent_role, f) for f in output.findings)
        if output.agent_role == AgentRole.RISK_CRITIC and output.summary in ("REVISE", "REJECT"):
            conflicts.append(f"{output.task_id}: {output.summary}")
    for source, role, finding in sources:
        claim = finding.claim
        if role == AgentRole.MACRO_ANALYST:
            risks.append(finding)
        if OPPOSITION.search(claim):
            opposition.append(finding)
            conflicts.append(f"{source}: {claim}")
        elif claim.lower().startswith("support:"):
            support.append(finding)
    return support, opposition, conflicts, risks, [f for _, _, f in sources]
