from .common import Confidence, Contract, Scope, Text


class StrategyHypothesis(Contract):
    hypothesis_id: Text
    title: Text
    description: Text
    instrument_scope: Scope
    timeframe: Text
    proposed_logic: Text
    assumptions: list[Text]
    evidence_refs: list[Text]
    confidence: Confidence
