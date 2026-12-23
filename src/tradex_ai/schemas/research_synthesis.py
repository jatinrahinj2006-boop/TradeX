from .common import Contract, Number, Text
from .finding import ResearchFinding
from .strategy_hypothesis import StrategyHypothesis


class ScoreExplanation(Contract):
    hypothesis_id: Text
    criterion: Text
    score: Number
    rationale: Text
    evidence_refs: list[Text]


class RejectedCandidate(Contract):
    hypothesis_id: Text
    reason: Text


class ResearchSynthesis(Contract):
    synthesis_summary: Text
    ranked_hypotheses: list[StrategyHypothesis]
    supporting_findings: list[ResearchFinding]
    contradictory_findings: list[ResearchFinding]
    unresolved_conflicts: list[Text]
    rejected_candidates: list[RejectedCandidate]
    scoring_breakdown: list[ScoreExplanation]
    evidence_refs: list[Text]
    warnings: list[Text]
