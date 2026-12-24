from typing import Self

from pydantic import Field, model_validator

from app.schemas.ingestion import Currency, Financial, Label, Observation, Timestamp


class MarketBar(Observation):
    instrument: Label
    timeframe: Label = Field(max_length=50)
    bar_open_at: Timestamp
    bar_close_at: Timestamp
    open_price: Financial
    high_price: Financial
    low_price: Financial
    close_price: Financial
    volume: Financial = Field(ge=0)
    currency: Currency
    adjustment_type: Label = "RAW"

    @model_validator(mode="after")
    def validate_bar(self) -> Self:
        if not self.bar_open_at < self.bar_close_at <= self.available_at:
            raise ValueError("Bar must close after opening and before or at availability")
        if not (self.low_price <= self.open_price <= self.high_price
                and self.low_price <= self.close_price <= self.high_price):
            raise ValueError("Open and close must lie within the low/high range")
        return self
