from math import isfinite

from ..schemas.research_synthesis import ScoreExplanation

DEFAULTS = {"confidence": 20, "references": 40, "support": 40, "conflict": 25, "assumptions": 10}


def weights_for(overrides):
    weights = DEFAULTS | (overrides or {})
    if weights.keys() != DEFAULTS.keys() or any(
        not isfinite(v) or not 0 <= v <= 100 for v in weights.values()
    ):
        raise ValueError("Expected known scoring weights in [0, 100]")
    if not weights["references"] or not weights["support"]:
        raise ValueError("Reference and support weights must be positive")
    return weights


def score(item, support, opposition, weights):
    refs = set(item.evidence_refs)
    linked = [f for f in support if refs.intersection(f.evidence_refs)]
    factors = {
        "confidence": (item.confidence if refs else 0, "Reported confidence gated by citations"),
        "references": (min(len(refs), 2) / 2, f"{len(refs)} distinct references"),
        "support": (int(bool(linked)), f"{len(linked)} supporting findings sharing references"),
        "conflict": (-int(bool(opposition)), f"{len(opposition)} run-wide objections"),
        "assumptions": (-min(len(set(item.assumptions)), 3) / 3, "Assumption count capped at 3"),
    }
    rows = []
    for name, (factor, reason) in factors.items():
        evidence = item.evidence_refs
        if name in ("support", "conflict"):
            findings = linked if name == "support" else opposition
            evidence = sorted({ref for f in findings for ref in f.evidence_refs})
        rows.append(ScoreExplanation(
            hypothesis_id=item.hypothesis_id, criterion=name,
            score=round(weights[name] * abs(factor), 6),
            rationale=f"{reason}. Weight {weights[name]}", evidence_refs=evidence,
        ))
    signed = sum(-row.score if row.criterion in ("conflict", "assumptions")
                 else row.score for row in rows)
    total = round(max(0, min(100, signed)), 6)
    rows.append(ScoreExplanation(
        hypothesis_id=item.hypothesis_id, criterion="total", score=total,
        rationale="Sum of signed contributions clipped to [0, 100]", evidence_refs=item.evidence_refs,
    ))
    return total, rows
