from typing import Annotated, Literal

from pydantic import Field, StrictBool

from .common import Contract, Number, Scope, Text
from .strategy_hypothesis import StrategyHypothesis


class Rule(Contract):
    feature: Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]*$")]
    operator: Literal[
        "LESS_THAN", "LESS_THAN_OR_EQUAL", "GREATER_THAN",
        "GREATER_THAN_OR_EQUAL", "EQUAL", "NOT_EQUAL",
    ]
    value: Number


class RuleGroup(Contract):
    operator: Literal["AND", "OR"]
    rules: Annotated[list["Rule | RuleGroup"], Field(min_length=2)]


Condition = Annotated[Rule | RuleGroup, Field(discriminator="operator")]


class StrategyProposal(Contract):
    strategy_id: Text
    proposal_version: Literal["v1"]
    strategy_name: Text
    hypothesis: StrategyHypothesis
    instrument_scope: Scope
    timeframe: Text
    entry_conditions: Condition
    exit_conditions: Condition
    parameters: dict[Text, Number | StrictBool | Text]
    position_sizing_assumptions: list[Text]
    stop_conditions: list[Condition]
    risk_controls: list[Text]
    evidence_refs: list[Text]
    assumptions: list[Text]
    uncertainty: list[Text]
    warnings: list[Text]
    critic_verdict: Text
