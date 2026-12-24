"""Vectorized, causal technical indicators for research and sweeps.

All functions accept one-dimensional finite numeric input and return float
NumPy arrays aligned to the input. Every output at index ``i`` depends only on
inputs up to index ``i``; future observations are never shifted backwards.
Warm-up positions are ``NaN``. These functions are research utilities and do
not implement portfolio accounting or performance metrics.
"""

from __future__ import annotations

from typing import Sequence

import numpy as np
import pandas as pd

ArrayLike = np.ndarray | Sequence[float]


def _as_1d_finite(values: ArrayLike, *, name: str = "values") -> np.ndarray:
    array = np.asarray(values, dtype=float)
    if array.ndim != 1:
        raise ValueError(f"{name} must be one-dimensional")
    if array.size and not np.isfinite(array).all():
        raise ValueError(f"{name} must contain finite numbers")
    return array


def _validate_window(window: int, *, name: str = "window") -> int:
    if not isinstance(window, int) or isinstance(window, bool) or window <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return int(window)


def sma(values: ArrayLike, window: int) -> np.ndarray:
    """Causal simple moving average aligned to ``values``.

    The first ``window - 1`` positions are ``NaN``.
    """

    array = _as_1d_finite(values)
    window = _validate_window(window)
    result = np.full(array.shape, np.nan, dtype=float)
    if array.size < window:
        return result
    windows = np.lib.stride_tricks.sliding_window_view(array, window)
    result[window - 1 :] = np.sum(windows, axis=1, dtype=float) / float(window)
    return result


def ema(values: ArrayLike, window: int) -> np.ndarray:
    """Causal exponential moving average with ``alpha = 2 / (window + 1)``.

    Seeded with the first value (``adjust=False`` convention) so output is
    available from bar 0. Uses pandas' vectorized Cython implementation of the
    causal recurrence.
    """

    array = _as_1d_finite(values)
    window = _validate_window(window)
    if array.size == 0:
        return np.empty(0, dtype=float)
    series = pd.Series(array, dtype="float64")
    return series.ewm(span=window, adjust=False).mean().to_numpy(dtype=float)


def rsi(values: ArrayLike, window: int = 14) -> np.ndarray:
    """Causal Wilder's Relative Strength Index aligned to ``values``.

    Uses the first ``window`` price changes to seed average gain/loss and then
    Wilder's recursive smoothing with ``alpha = 1 / window``. Positions before
    bar index ``window`` are ``NaN``. When both average gain and average loss
    are zero (flat prices), RSI is defined as neutral ``50.0``.
    """

    array = _as_1d_finite(values)
    window = _validate_window(window)
    result = np.full(array.shape, np.nan, dtype=float)
    if array.size <= window:
        return result

    deltas = np.diff(array)
    gains = np.maximum(deltas, 0.0)
    losses = np.maximum(-deltas, 0.0)
    seed_gain = float(np.mean(gains[:window]))
    seed_loss = float(np.mean(losses[:window]))

    tail_gain = gains[window:]
    tail_loss = losses[window:]
    # Prepending the SMA seed to the remaining changes lets pandas apply the
    # causal Wilder recurrence (alpha=1/window) exactly while staying vectorized.
    avg_gain = (
        pd.Series(np.concatenate(([seed_gain], tail_gain)), dtype="float64")
        .ewm(alpha=1.0 / window, adjust=False)
        .mean()
        .to_numpy(dtype=float)
    )
    avg_loss = (
        pd.Series(np.concatenate(([seed_loss], tail_loss)), dtype="float64")
        .ewm(alpha=1.0 / window, adjust=False)
        .mean()
        .to_numpy(dtype=float)
    )

    with np.errstate(divide="ignore", invalid="ignore"):
        relative_strength = np.divide(
            avg_gain,
            avg_loss,
            out=np.full(avg_gain.shape, np.inf, dtype=float),
            where=avg_loss != 0,
        )
        rsi_values = 100.0 - (100.0 / (1.0 + relative_strength))

    zero_loss = avg_loss == 0.0
    zero_gain = avg_gain == 0.0
    rsi_values = np.where(zero_loss & (avg_gain > 0.0), 100.0, rsi_values)
    rsi_values = np.where(zero_gain & (avg_loss > 0.0), 0.0, rsi_values)
    rsi_values = np.where(zero_loss & zero_gain, 50.0, rsi_values)

    result[window:] = rsi_values
    return result


__all__ = ["ema", "rsi", "sma"]
