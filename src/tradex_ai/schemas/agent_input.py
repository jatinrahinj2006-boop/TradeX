from datetime import datetime
from typing import Annotated

from pydantic import AwareDatetime, BeforeValidator, JsonValue

from .common import AgentRole, Contract, Number, Scope, Text


def require_timestamp(value: object) -> str | datetime:
    if not isinstance(value, (str, datetime)):
        raise ValueError("Expected a timezone-aware datetime or ISO timestamp")
    return value


Timestamp = Annotated[AwareDatetime, BeforeValidator(require_timestamp)]


class Observation(Contract):
    name: Text
    value: Number
    observed_at: Timestamp
    unit: Text | None = None


class InstrumentObservation(Observation):
    instrument: Text


class NewsEvent(Contract):
    headline: Text
    published_at: Timestamp
    source: Text


class Portfolio(Contract):
    positions: dict[Text, Number]
    cash: Number | None = None


class AgentTask(Contract):
    run_id: Text
    task_id: Text
    agent_role: AgentRole
    objective: Text
    context_snapshot_id: Text
    instrument_scope: Scope
    timeframe: Text
    time_cutoff: Timestamp
    allowed_tools: list[Text]
    constraints: dict[Text, JsonValue]
    output_schema: Text

    market_data: list[InstrumentObservation] | None = None
    technical_indicators: list[InstrumentObservation] | None = None
    news_and_events: list[NewsEvent] | None = None
    macroeconomic_information: list[Observation] | None = None
    portfolio_information: Portfolio | None = None
