"""Market-data validation, provenance, and sequential feed interfaces."""

from .calendar import ContinuousCalendar, TradingCalendar, WeekdayCalendar, resolve_calendar
from .feed import MarketDataFeed, MarketDataView
from .snapshot import DataGap, DataSnapshot
from .validator import VALIDATOR_VERSION, ValidatedMarketData, validate_market_data

__all__ = [
    "ContinuousCalendar",
    "DataGap",
    "DataSnapshot",
    "MarketDataFeed",
    "MarketDataView",
    "TradingCalendar",
    "VALIDATOR_VERSION",
    "ValidatedMarketData",
    "WeekdayCalendar",
    "resolve_calendar",
    "validate_market_data",
]
