"""Sequential market-data feed and look-ahead-bounded views."""

from __future__ import annotations

from datetime import datetime
from types import MappingProxyType
from typing import Mapping

import numpy as np

from ..exceptions import LookAheadError
from ..models import Bar
from .validator import NUMERIC_COLUMNS, ValidatedMarketData

MARKET_COLUMNS = set(NUMERIC_COLUMNS)


class MarketDataView:
    """A bounded view of market data visible through a specific bar index.

    Strategies receive this object rather than the full dataset. The view owns
    isolated, read-only copies of only the visible prefix, so attempted access
    beyond ``current_index`` raises :class:`LookAheadError` and private-array
    mutation cannot alter feed storage. In-process Python strategies are still
    trusted code, not a security sandbox.
    """

    __slots__ = ("_symbol", "_arrays", "_timestamps", "_current_index")

    def __init__(
        self,
        symbol: str,
        arrays: Mapping[str, np.ndarray],
        timestamps: tuple[datetime, ...],
        current_index: int,
    ) -> None:
        self._symbol = symbol
        isolated: dict[str, np.ndarray] = {}
        for column, values in arrays.items():
            # Copy first, then make the copy read-only. A numpy view would keep
            # a ``.base`` reference to the feed's full writable array.
            copied = np.array(values, dtype=float, copy=True)
            copied.setflags(write=False)
            isolated[column] = copied
        self._arrays = MappingProxyType(isolated)
        self._timestamps = tuple(timestamps)
        self._current_index = current_index

    @property
    def symbol(self) -> str:
        return self._symbol

    @property
    def current_index(self) -> int:
        return self._current_index

    @property
    def bar_count(self) -> int:
        return self._current_index + 1

    def _check_column(self, column: str) -> None:
        if column not in MARKET_COLUMNS:
            valid = ", ".join(sorted(MARKET_COLUMNS))
            raise KeyError(f"unknown market-data column {column!r}; expected one of: {valid}")

    def history(self, column: str, length: int | None = None) -> np.ndarray:
        """Return a copy of visible values for ``column`` up to the current bar."""

        self._check_column(column)
        if length is not None:
            if not isinstance(length, int) or isinstance(length, bool) or length <= 0:
                raise ValueError("length must be a positive integer or None")
        end = self._current_index + 1
        start = 0 if length is None else max(0, end - length)
        return self._arrays[column][start:end].copy()

    def latest(self, column: str) -> float:
        """Return the value of ``column`` at the current bar."""

        self._check_column(column)
        return float(self._arrays[column][self._current_index])

    def bar(self, index: int) -> Bar:
        """Return a bar by absolute index, rejecting future or invalid indices."""

        if not isinstance(index, int) or isinstance(index, bool):
            raise TypeError("bar index must be an integer")
        if index < 0:
            raise IndexError("bar index must be non-negative")
        if index > self._current_index:
            raise LookAheadError(
                f"attempted to access bar {index} while current visible bar is {self._current_index}"
            )
        return Bar(
            index=index,
            timestamp=self._timestamps[index],
            open=float(self._arrays["open"][index]),
            high=float(self._arrays["high"][index]),
            low=float(self._arrays["low"][index]),
            close=float(self._arrays["close"][index]),
            volume=float(self._arrays["volume"][index]),
        )

    def current_bar(self) -> Bar:
        return self.bar(self._current_index)

    def timestamps(self) -> tuple[datetime, ...]:
        """Return visible timestamps through the current bar."""

        return self._timestamps[: self._current_index + 1]


class MarketDataFeed:
    """Chronological feed over validated market data."""

    def __init__(self, data: ValidatedMarketData) -> None:
        self._data = data
        self._symbol = data.symbol
        self._arrays: dict[str, np.ndarray] = {
            column: data.frame[column].to_numpy(dtype=float, copy=True)
            for column in NUMERIC_COLUMNS
        }
        self._timestamps: tuple[datetime, ...] = tuple(
            timestamp.to_pydatetime() for timestamp in data.frame["timestamp"]
        )
        self._length = len(self._timestamps)

    def __len__(self) -> int:
        return self._length

    @property
    def symbol(self) -> str:
        return self._symbol

    @property
    def snapshot(self):
        return self._data.snapshot

    def get_bar(self, index: int) -> Bar:
        """Return the bar at absolute ``index``."""

        if not isinstance(index, int) or isinstance(index, bool):
            raise TypeError("bar index must be an integer")
        if index < 0 or index >= self._length:
            raise IndexError(f"bar index {index} out of range 0..{self._length - 1}")
        return Bar(
            index=index,
            timestamp=self._timestamps[index],
            open=float(self._arrays["open"][index]),
            high=float(self._arrays["high"][index]),
            low=float(self._arrays["low"][index]),
            close=float(self._arrays["close"][index]),
            volume=float(self._arrays["volume"][index]),
        )

    def view_through(self, index: int) -> MarketDataView:
        """Return a strategy-safe view containing bars 0..``index`` only."""

        if not isinstance(index, int) or isinstance(index, bool):
            raise TypeError("bar index must be an integer")
        if index < 0 or index >= self._length:
            raise IndexError(f"bar index {index} out of range 0..{self._length - 1}")
        end = index + 1
        return MarketDataView(
            symbol=self._symbol,
            arrays={column: values[:end] for column, values in self._arrays.items()},
            timestamps=self._timestamps[:end],
            current_index=index,
        )
