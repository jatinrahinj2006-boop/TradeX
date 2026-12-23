from __future__ import annotations

import numpy as np
import pytest

from research.indicators import ema, rsi, sma


def test_vectorized_sma_matches_expected_values_and_warmup():
    result = sma([1.0, 2.0, 3.0, 4.0, 5.0], 3)
    assert np.isnan(result[0]) and np.isnan(result[1])
    assert np.allclose(result[2:], [2.0, 3.0, 4.0])


def test_vectorized_sma_short_input_and_window_one():
    assert np.isnan(sma([1.0, 2.0], 3)).all()
    values = np.array([1.0, -2.0, 3.5])
    assert np.allclose(sma(values, 1), values)


def test_vectorized_ema_expected_causal_recurrence():
    result = ema([1.0, 2.0, 3.0, 4.0, 5.0], 3)
    # alpha = 2 / (3 + 1) = 0.5, seeded with the first observation.
    assert np.allclose(result, [1.0, 1.5, 2.25, 3.125, 4.0625])


def test_vectorized_ema_empty_and_window_one():
    assert ema([], 3).shape == (0,)
    values = np.array([2.0, 4.0, 6.0])
    assert np.allclose(ema(values, 1), values)


def test_vectorized_rsi_known_wilder_values():
    # Prices: [1, 2, 3, 2, 2, 4], window=3.
    # At index 3, seed avg_gain=2/3, avg_loss=1/3 -> RSI = 200/3.
    # Index 4: delta=0 -> RSI unchanged.
    # Index 5: delta=+2 -> avg_gain=26/27, avg_loss=4/27 -> RSI = 86.666...
    result = rsi([1.0, 2.0, 3.0, 2.0, 2.0, 4.0], 3)
    assert np.isnan(result[:3]).all()
    assert np.allclose(result[3:], [200.0 / 3.0, 200.0 / 3.0, 260.0 / 3.0])


def test_vectorized_rsi_flat_rising_falling_edge_cases():
    flat = rsi([5.0] * 8, 3)
    assert np.isnan(flat[:3]).all()
    assert np.allclose(flat[3:], 50.0)

    rising = rsi([1.0, 2.0, 3.0, 4.0, 5.0], 2)
    assert np.isnan(rising[:2]).all()
    assert np.allclose(rising[2:], 100.0)

    falling = rsi([5.0, 4.0, 3.0, 2.0, 1.0], 2)
    assert np.isnan(falling[:2]).all()
    assert np.allclose(falling[2:], 0.0)


def test_vectorized_indicators_are_causal():
    values = [1.0, 4.0, 2.0, 8.0, 3.0, 7.0, 5.0, 6.0, 9.0, 4.0]
    altered = list(values)
    altered[6:] = [1000.0, -500.0, 2000.0, 1.0]
    for function in (sma, ema, rsi):
        base = function(values, 3) if function is not rsi else function(values, 3)
        changed = function(altered, 3) if function is not rsi else function(altered, 3)
        assert np.allclose(base[:6], changed[:6], equal_nan=True)
        assert not np.allclose(base[6:], changed[6:], equal_nan=True)


@pytest.mark.parametrize("function", [sma, ema, rsi])
def test_vectorized_indicators_reject_invalid_inputs(function):
    with pytest.raises(ValueError):
        function([1.0, float("nan")], 2)
    with pytest.raises(ValueError):
        function([[1.0, 2.0], [3.0, 4.0]], 2)
    for invalid_window in (0, -1, 1.5, True):
        with pytest.raises(ValueError):
            function([1.0, 2.0, 3.0], invalid_window)
