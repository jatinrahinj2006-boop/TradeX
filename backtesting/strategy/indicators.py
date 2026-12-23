"""Technical indicator calculations.

Pure indicator functions are provided for testing and offline analysis. The
reference strategy updates its own state sequentially so it cannot see future
bars.
"""

from __future__ import annotations

import numpy as np


def sma(values: np.ndarray | list[float] | tuple[float, ...], window: int) -> np.ndarray:
    """Return a simple moving average aligned to ``values``.

    Warm-up positions are ``NaN``. The calculation uses only values up to each
    output position; it does not shift future observations backwards.
    """

    if not isinstance(window, int) or isinstance(window, bool) or window <= 0:
        raise ValueError("window must be a positive integer")
    array = np.asarray(values, dtype=float)
    if array.ndim != 1:
        raise ValueError("values must be one-dimensional")
    if not np.isfinite(array).all():
        raise ValueError("values must contain finite numbers")

    result = np.full(array.shape, np.nan, dtype=float)
    if len(array) < window:
        return result
    cumsum = np.cumsum(np.insert(array, 0, 0.0))
    result[window - 1 :] = (cumsum[window:] - cumsum[:-window]) / float(window)
    return result
