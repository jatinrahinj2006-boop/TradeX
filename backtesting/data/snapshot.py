"""Provenance and gap records for validated market data."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ..models import serialize


@dataclass(frozen=True)
class DataGap:
    """A detected interval between consecutive bars exceeding the normal spacing."""

    previous_timestamp: datetime
    next_timestamp: datetime
    delta_seconds: float
    expected_interval_seconds: float
    missing_intervals: int

    def to_dict(self) -> dict[str, Any]:
        return serialize(self)


@dataclass(frozen=True)
class DataSnapshot:
    """Immutable provenance snapshot for a validated input dataset."""

    symbol: str
    row_count: int
    start_timestamp: datetime
    end_timestamp: datetime
    columns: tuple[str, ...]
    timezone: str
    sha256: str
    bar_interval_seconds: float | None
    gaps: tuple[DataGap, ...]
    validator_version: str

    def to_dict(self) -> dict[str, Any]:
        return serialize(self)
