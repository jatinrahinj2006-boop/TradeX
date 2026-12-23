"""Deterministic synthetic market-data helpers for backtesting tests."""

from __future__ import annotations

from typing import Sequence

import pandas as pd


def make_ohlcv(
    closes: Sequence[float],
    *,
    opens: Sequence[float] | None = None,
    highs: Sequence[float] | None = None,
    lows: Sequence[float] | None = None,
    volumes: Sequence[float] | None = None,
    symbol_start: str = "2024-01-01",
    freq: str = "D",
) -> pd.DataFrame:
    """Build a deterministic valid OHLCV frame from close prices.

    If opens are omitted, each bar opens at the prior close (first bar opens at
    its close). High/low default to a fixed envelope around open/close.
    """

    closes = [float(value) for value in closes]
    count = len(closes)
    if opens is None:
        opens = [closes[0], *list(closes[:-1])]
    opens = [float(value) for value in opens]
    if highs is None:
        highs = [max(o, c) + 1.0 for o, c in zip(opens, closes)]
    highs = [float(value) for value in highs]
    if lows is None:
        lows = [min(o, c) - 1.0 for o, c in zip(opens, closes)]
    lows = [float(value) for value in lows]
    if volumes is None:
        volumes = [1000.0] * count
    volumes = [float(value) for value in volumes]
    timestamps = pd.date_range(symbol_start, periods=count, freq=freq, tz="UTC")
    return pd.DataFrame(
        {
            "timestamp": timestamps,
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": volumes,
        }
    )
