from typing import Self

from pydantic import model_validator

from app.schemas.ingestion import Contract, Currency, Financial, Label, Observation, Timestamp


class Position(Contract):
    instrument: Label
    quantity: Financial
    average_cost: Financial
    market_price: Financial
    market_value: Financial
    currency: Currency


class PortfolioSnapshot(Observation):
    portfolio_reference: Label
    base_currency: Currency
    cash_balance: Financial
    net_asset_value: Financial
    positions: tuple[Position, ...]
    as_of: Timestamp

    @model_validator(mode="after")
    def check_valuation(self) -> Self:
        if self.as_of > self.available_at:
            raise ValueError("Portfolio cannot be available before valuation")
        return self
