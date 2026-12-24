"""Immutable scope and research inputs for the offline quality service."""
from typing import Self
from uuid import UUID

from pydantic import ConfigDict, Field, field_validator, model_validator

from app.data.availability import _validated_window
from app.data.registry import Category
from app.schemas.ingestion import Contract, DataWindow, Label
from app.schemas.macro import MacroObservation
from app.schemas.market import MarketBar
from app.schemas.news import NewsEvent
from app.schemas.portfolio import PortfolioSnapshot
from app.schemas.quality import DataQualityReport, QualityPolicy


class DataQualityRequest(Contract):
    model_config = ConfigDict(revalidate_instances="always")

    window: DataWindow
    instruments: tuple[Label, ...] = Field(min_length=1)
    timeframe: Label = Field(max_length=50)
    indicators: tuple[Label, ...] = Field(min_length=1)
    portfolio_reference: Label
    policy: QualityPolicy = QualityPolicy()
    market_source_id: UUID
    news_source_id: UUID
    macro_source_id: UUID
    portfolio_source_id: UUID
    adjustment_type: Label = "RAW"
    region: Label | None = None

    @field_validator("window", mode="before")
    @classmethod
    def validate_window(cls, value: object) -> DataWindow:
        # Check precision before Pydantic can truncate a raw cutoff.
        return _validated_window(value)

    @field_validator("policy", mode="before")
    @classmethod
    def validate_policy(cls, value: object) -> object:
        return dict(value) if isinstance(value, QualityPolicy) else value

    @field_validator("instruments", "indicators")
    @classmethod
    def canonical_names(cls, names: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(sorted(set(names)))


class ResearchReadyDataBundle(Contract):
    """Structural checks only. Use evaluate_data_quality for pipeline validation."""
    request: DataQualityRequest
    market: tuple[MarketBar, ...]
    news: tuple[NewsEvent, ...]
    macro: tuple[MacroObservation, ...]
    portfolio: tuple[PortfolioSnapshot, ...]
    quality_report: DataQualityReport

    @model_validator(mode="after")
    def check_consistency(self) -> Self:
        request = self.request
        report = self.quality_report
        if not report.research_ready:
            raise ValueError("Failed quality report cannot authorize research")
        if report.window != request.window or report.policy != request.policy:
            raise ValueError("Report window or policy differs from request")

        groups = {
            Category.MARKET: (self.market, request.market_source_id),
            Category.NEWS: (self.news, request.news_source_id),
            Category.MACRO: (self.macro, request.macro_source_id),
            Category.PORTFOLIO: (self.portfolio, request.portfolio_source_id),
        }
        window = request.window
        for category in report.categories:
            rows, source = groups[category.category]
            if len(rows) != category.counts.accepted:
                raise ValueError("Bundle size differs from accepted count")
            for row in rows:
                if row.source_id != source or row.data_mode != window.data_mode:
                    raise ValueError("Observation provenance differs from request")
                if not window.range_start <= row.available_at <= window.as_of:
                    raise ValueError("Observation outside historical window")

        instruments = set(request.instruments)
        if any(bar.instrument not in instruments or bar.timeframe != request.timeframe
               or bar.adjustment_type != request.adjustment_type for bar in self.market):
            raise ValueError("Market observations outside request scope")
        if any(event.instruments and instruments.isdisjoint(event.instruments) for event in self.news):
            raise ValueError("News outside request scope")
        indicators = set(request.indicators)
        if any(row.indicator_code not in indicators or
               (request.region is not None and row.region != request.region) for row in self.macro):
            raise ValueError("Macro observations outside request scope")
        if any(row.portfolio_reference != request.portfolio_reference for row in self.portfolio):
            raise ValueError("Portfolio outside request scope")
        return self
