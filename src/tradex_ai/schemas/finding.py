from .common import Confidence, Contract, Text


class ResearchFinding(Contract):
    claim: Text
    evidence_refs: list[Text]
    confidence: Confidence
