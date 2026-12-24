from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, pattern=r"\S")]
Scope = Annotated[list[Text], Field(min_length=1)]
Number = Annotated[float, Field(strict=True)]
Confidence = Annotated[
    Number,
    Field(ge=0, le=1, description="Model-reported confidence, not a calibrated probability."),
]


class AgentRole(StrEnum):
    MARKET_ANALYST = "MARKET_ANALYST"
    TECHNICAL_ANALYST = "TECHNICAL_ANALYST"
    NEWS_ANALYST = "NEWS_ANALYST"
    MACRO_ANALYST = "MACRO_ANALYST"
    STRATEGY_RESEARCHER = "STRATEGY_RESEARCHER"
    RISK_CRITIC = "RISK_CRITIC"


class AgentStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    SUCCESS = "SUCCESS"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    TIMEOUT = "TIMEOUT"
