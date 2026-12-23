"""Explicit market-calendar hooks for gap detection.

The default :class:`ContinuousCalendar` treats the sampled frequency as a
continuous grid (for example 24/7 crypto markets).  :class:`WeekdayCalendar`
models a Mon-Fri session calendar and can optionally exclude explicit holiday
dates.  It is intentionally small: it is not a full exchange calendar and does
not model intraday sessions, half-days, or time zones.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Protocol, runtime_checkable


@runtime_checkable
class TradingCalendar(Protocol):
    """Calendar interface used by the market-data validator."""

    name: str

    def is_trading_day(self, day: date) -> bool:
        """Return whether ``day`` is a trading day for this calendar."""

    def missing_intervals(
        self,
        previous: datetime,
        next: datetime,
        interval_seconds: float,
    ) -> int:
        """Return the number of expected bars missing between two timestamps."""


@dataclass(frozen=True)
class ContinuousCalendar:
    """24/7 continuous schedule used when no market calendar is specified."""

    name: str = "continuous"

    def is_trading_day(self, day: date) -> bool:
        return True

    def missing_intervals(
        self,
        previous: datetime,
        next: datetime,
        interval_seconds: float,
    ) -> int:
        delta_seconds = (next - previous).total_seconds()
        if delta_seconds <= 0 or interval_seconds <= 0:
            return 0
        ratio = delta_seconds / interval_seconds
        # A tolerance just below an integer avoids declaring a gap for an exact
        # one-interval step while detecting an exact boundary step such as 2x.
        steps = max(1, int(math.ceil(ratio - 1e-9)))
        return max(0, steps - 1)


@dataclass(frozen=True)
class WeekdayCalendar:
    """Mon-Fri calendar with explicit optional holiday dates.

    This models daily stock-market-style sessions.  It does not model intraday
    market hours, exchange-specific holidays, or shortened sessions; callers
    that need those must supply a fuller :class:`TradingCalendar` implementation.
    """

    holidays: frozenset[date] = frozenset()
    name: str = "weekdays"

    def __post_init__(self) -> None:
        normalized = frozenset(
            day.date() if isinstance(day, datetime) else day for day in self.holidays
        )
        object.__setattr__(self, "holidays", normalized)

    def is_trading_day(self, day: date) -> bool:
        return day.weekday() < 5 and day not in self.holidays

    def missing_intervals(
        self,
        previous: datetime,
        next: datetime,
        interval_seconds: float,
    ) -> int:
        if interval_seconds <= 0:
            return 0
        # Step along the expected sampling grid and count expected bars whose
        # date is a trading day.  Weekends and configured holidays are skipped.
        cursor = previous + timedelta(seconds=interval_seconds)
        missing = 0
        guard = 0
        while cursor < next and guard < 1_000_000:
            if self.is_trading_day(cursor.date()):
                missing += 1
            cursor += timedelta(seconds=interval_seconds)
            guard += 1
        return missing


def resolve_calendar(value: str | TradingCalendar | None) -> TradingCalendar:
    """Resolve a calendar name or instance into a calendar implementation."""

    if value is None:
        return ContinuousCalendar()
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"continuous", "24/7", "crypto"}:
            return ContinuousCalendar()
        if normalized in {"weekdays", "weekday", "stock"}:
            return WeekdayCalendar()
        raise ValueError(
            "calendar must be one of 'continuous' or 'weekdays', or a TradingCalendar"
        )
    if not isinstance(value, TradingCalendar):
        raise TypeError("calendar must be a calendar name or TradingCalendar instance")
    return value
