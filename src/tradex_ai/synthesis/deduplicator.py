import re

from ..schemas import AgentOutput, AgentRole, AgentTask, StrategyHypothesis


def unique(items):
    return list(dict.fromkeys(items))


def candidates(seed: AgentTask, outputs: list[AgentOutput], warnings: list[str]):
    originals = [
        StrategyHypothesis.model_validate(item)
        for item in seed.constraints.get("candidate_hypotheses", [])
    ]
    for output in outputs:
        if output.agent_role != AgentRole.STRATEGY_RESEARCHER:
            continue
        for index, finding in enumerate(output.findings, 1):
            match = re.match(r"hypothesis:\s*(.+)", finding.claim, re.I | re.S)
            if match:
                logic = match[1].strip()
                originals.append(StrategyHypothesis(
                    hypothesis_id=f"{output.task_id}:{index}", title=logic,
                    description=finding.claim, proposed_logic=logic,
                    instrument_scope=seed.instrument_scope, timeframe=seed.timeframe,
                    assumptions=output.assumptions, evidence_refs=finding.evidence_refs,
                    confidence=finding.confidence,
                ))
    groups = {}
    ids = set()
    for item in originals:
        if item.hypothesis_id in ids:
            original = item.hypothesis_id
            suffix = 2
            while f"{original}#{suffix}" in ids:
                suffix += 1
            item.hypothesis_id = f"{original}#{suffix}"
            warnings.append(f"Repeated ID {original} disambiguated as {item.hypothesis_id}")
        ids.add(item.hypothesis_id)
        logic = " ".join(item.proposed_logic.casefold().split()).removesuffix(".")
        key = (tuple(sorted(item.instrument_scope)), item.timeframe, logic)
        if key not in groups:
            groups[key] = item.model_copy(deep=True)
            continue
        first = groups[key]
        first.assumptions = unique(first.assumptions + item.assumptions)
        first.evidence_refs = unique(first.evidence_refs + item.evidence_refs)
        first.confidence = min(first.confidence, item.confidence)
        warnings.append(f"Duplicate {item.hypothesis_id} merged into {first.hypothesis_id}")
    return list(groups.values())
