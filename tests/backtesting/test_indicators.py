from __future__ import annotations

import numpy as np
import pytest

from backtesting.strategy.indicators import sma


def test_sma_known_values():
    result = sma([1.0, 2.0, 3.0, 4.0, 5.0], 3)
    assert np.isnan(result[0]) and np.isnan(result[1])
    assert np.allclose(result[2:], [2.0, 3.0, 4.0])


def test_sma_insufficient_history_returns_nan():
    result = sma([1.0, 2.0], 3)
    assert np.isnan(result).all()


def test_sma_window_one_equals_input():
    values = np.array([1.0, -2.0, 3.5])
    assert np.allclose(sma(values, 1), values)


def test_sma_is_causal():
    base = sma([1.0, 2.0, 3.0, 4.0, 5.0], 2)
    changed_future = sma([1.0, 2.0, 3.0, 4.0, 5000.0], 2)
    assert np.allclose(base[:4], changed_future[:4], equal_nan=True)
    assert base[4] != changed_future[4]


@pytest.mark.parametrize("window", [0, -1, 1.5, True])
def test_sma_invalid_window(window):
    with pytest.raises(ValueError):
        sma([1.0, 2.0], window)


def test_sma_rejects_invalid_values():
    with pytest.raises(ValueError):
        sma([1.0, float("nan")], 1)
    with pytest.raises(ValueError):
        sma([[1.0, 2.0]], 1)
