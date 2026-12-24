from datetime import date
from typing import Self

from pydantic import model_validator

from app.schemas.ingestion import Financial, Label, Observation, Timestamp


class MacroObservation(Observation):
    indicator_code: Label
    region: Label
    reference_period_start: date
    reference_period_end: date
    value: Financial
    unit: Label
    released_at: Timestamp

    @model_validator(mode="after")
    def check_release(self) -> Self:
        if self.reference_period_end < self.reference_period_start:
            raise ValueError("Reference period ends before it starts")
        if self.released_at > self.available_at:
            raise ValueError("Observation cannot be available before release")
        return self
