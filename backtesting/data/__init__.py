"""Market-data validation, provenance, and sequential feed interfaces."""

from .feed import MarketDataFeed, MarketDataView
from .snapshot import DataGap, DataSnapshot
from .validator import VALIDATOR_VERSION, ValidatedMarketData, validate_market_data

__all__ = [
    "DataGap",
    "DataSnapshot",
    "MarketDataFeed",
    "MarketDataView",
    "VALIDATOR_VERSION",
    "ValidatedMarketData",
    "validate_market_data",
]
