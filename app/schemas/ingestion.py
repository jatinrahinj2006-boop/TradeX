"""Shared, immutable contracts for synthetic input data."""
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AfterValidator, AwareDatetime, BaseModel, BeforeValidator, ConfigDict,
    Field, StringConstraints, model_validator,
)


class DataMode(StrEnum):
    SAMPLE = "SAMPLE"
    REAL = "REAL"


def _explicit_time(value: object) -> object:
    # Pydantic otherwise infers seconds or milliseconds for bare numbers.
    if not isinstance(value, (str, datetime)) or (
        isinstance(value, str) and not (":" in value and "-" in value)
    ):
        raise ValueError("Provide a datetime or ISO timestamp with an explicit offset")
    return value


Timestamp = Annotated[
    AwareDatetime, BeforeValidator(_explicit_time),
    AfterValidator(lambda value: value.astimezone(UTC)),
]
Financial = Annotated[Decimal, Field(allow_inf_nan=False)]
Currency = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, pattern=r"^[^\x00]+$")]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Observation(Contract):
    source_id: UUID
    source_reference: Annotated[str, StringConstraints(pattern=r"\S")]
    data_mode: Literal[DataMode.SAMPLE] = Field(description="Synthetic sample data only")
    available_at: Timestamp
    ingested_at: Timestamp
    revision_number: int = Field(default=1, ge=1, strict=True)


class DataWindow(Contract):
    """Inclusive availability cutoff for a provider request."""
    range_start: Timestamp
    as_of: Timestamp
    data_mode: Literal[DataMode.SAMPLE]

    @model_validator(mode="after")
    def ordered_window(self) -> Self:
        if self.range_start > self.as_of:
            raise ValueError("range_start cannot exceed as_of")
        return self
