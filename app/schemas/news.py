from enum import StrEnum
from typing import Self

from pydantic import model_validator

from app.schemas.ingestion import Label, Observation, Timestamp


class EventType(StrEnum):
    COMPANY_ANNOUNCEMENT = "COMPANY_ANNOUNCEMENT"
    EARNINGS = "EARNINGS"
    ECONOMIC_RELEASE = "ECONOMIC_RELEASE"
    POLICY_DECISION = "POLICY_DECISION"
    INDUSTRY_EVENT = "INDUSTRY_EVENT"
    GENERAL_NEWS = "GENERAL_NEWS"
    OTHER = "OTHER"


class NewsEvent(Observation):
    headline: Label
    summary: str | None = None
    event_type: EventType
    instruments: tuple[Label, ...] = ()
    occurred_at: Timestamp | None = None
    published_at: Timestamp

    @model_validator(mode="after")
    def check_publication(self) -> Self:
        if self.published_at > self.available_at:
            raise ValueError("News cannot be available before publication")
        return self
