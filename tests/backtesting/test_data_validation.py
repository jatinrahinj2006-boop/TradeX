from __future__ import annotations

import pandas as pd
import pytest

from backtesting.data import MarketDataFeed, validate_market_data
from backtesting.exceptions import DataValidationError, LookAheadError
from backtesting.models import GapPolicy
from tests.backtesting.conftest import make_ohlcv


def test_valid_data_produces_deterministic_snapshot():
    frame = make_ohlcv([100, 101, 102])
    first = validate_market_data(frame, "TEST")
    second = validate_market_data(frame.copy(), "TEST")

    assert first.snapshot.row_count == 3
    assert first.snapshot.symbol == "TEST"
    assert first.snapshot.columns == ("timestamp", "open", "high", "low", "close", "volume")
    assert first.snapshot.sha256 == second.snapshot.sha256
    assert first.snapshot.validator_version == "1.0"
    assert first.snapshot.bar_interval_seconds == pytest.approx(86400.0)
    assert len(first.snapshot.gaps) == 0
    assert str(first.frame["timestamp"].dt.tz) == "UTC"


def test_validation_copies_input_and_normalizes_index():
    frame = make_ohlcv([100, 101, 102])
    frame.index = [10, 20, 30]
    validated = validate_market_data(frame, "TEST")
    assert list(validated.frame.index) == [0, 1, 2]
    frame.loc[10, "close"] = 999
    assert validated.frame.loc[0, "close"] == 100


@pytest.mark.parametrize("mutator", ["missing_column", "empty", "duplicate", "unordered"])
def test_structural_validation_errors(mutator):
    frame = make_ohlcv([100, 101, 102])
    if mutator == "missing_column":
        frame = frame.drop(columns=["volume"])
    elif mutator == "empty":
        frame = frame.iloc[0:0]
    elif mutator == "duplicate":
        frame.loc[1, "timestamp"] = frame.loc[0, "timestamp"]
    elif mutator == "unordered":
        frame.loc[[0, 1], "timestamp"] = [frame.loc[1, "timestamp"], frame.loc[0, "timestamp"]]

    with pytest.raises(DataValidationError):
        validate_market_data(frame, "TEST")


@pytest.mark.parametrize(
    "bad_row",
    [
        {"open": float("nan")},
        {"close": float("inf")},
        {"high": 90.0, "low": 99.0},
        {"high": 99.0, "low": 101.0},
        {"close": 0.0},
        {"volume": -1.0},
        {"open": "not-a-number"},
    ],
)
def test_invalid_values_are_rejected(bad_row):
    frame = make_ohlcv([100, 101, 102])
    for column, value in bad_row.items():
        if isinstance(value, str):
            frame[column] = frame[column].astype(object)
        frame.loc[1, column] = value
    with pytest.raises(DataValidationError):
        validate_market_data(frame, "TEST")


def test_ohlc_relationship_checks():
    frame = make_ohlcv([100, 101, 102])
    frame.loc[1, "high"] = frame.loc[1, "close"] - 1.0
    with pytest.raises(DataValidationError, match="high must be"):
        validate_market_data(frame, "TEST")

    frame = make_ohlcv([100, 101, 102])
    frame.loc[1, "low"] = frame.loc[1, "open"] + 1.0
    with pytest.raises(DataValidationError, match="low must be"):
        validate_market_data(frame, "TEST")


def test_gap_detection_warns_without_filling():
    frame = make_ohlcv([100, 101, 102, 103])
    frame.loc[3, "timestamp"] = frame.loc[2, "timestamp"] + pd.Timedelta(days=3)
    validated = validate_market_data(frame, "TEST", gap_policy=GapPolicy.WARN)
    assert len(validated.frame) == 4  # no synthetic bars inserted
    assert len(validated.snapshot.gaps) == 1
    gap = validated.snapshot.gaps[0]
    assert gap.missing_intervals == 2
    assert gap.delta_seconds == pytest.approx(3 * 86400.0)


def test_gap_policy_raise_rejects_gapped_data():
    frame = make_ohlcv([100, 101, 102, 103])
    frame.loc[3, "timestamp"] = frame.loc[2, "timestamp"] + pd.Timedelta(days=3)
    with pytest.raises(DataValidationError, match="gaps"):
        validate_market_data(frame, "TEST", gap_policy=GapPolicy.RAISE)


def test_feed_bounded_view_prevents_future_access():
    frame = make_ohlcv([100, 101, 102, 103])
    validated = validate_market_data(frame, "TEST")
    feed = MarketDataFeed(validated)

    assert len(feed) == 4
    assert feed.get_bar(0).close == 100.0
    view = feed.view_through(1)
    assert view.bar_count == 2
    assert view.current_index == 1
    assert view.latest("close") == 101.0
    assert list(view.history("close")) == [100.0, 101.0]
    assert list(view.history("close", 1)) == [101.0]
    assert view.bar(1).close == 101.0
    assert view.current_bar().index == 1

    with pytest.raises(LookAheadError):
        view.bar(2)
    with pytest.raises(KeyError):
        view.history("unknown")
    with pytest.raises(IndexError):
        view.bar(-1)


def test_feed_view_future_access_cannot_leak_later_bar():
    frame = make_ohlcv([100, 101, 102, 103])
    validated = validate_market_data(frame, "TEST")
    view = MarketDataFeed(validated).view_through(0)
    with pytest.raises(LookAheadError):
        view.bar(1)
    with pytest.raises(LookAheadError):
        view.bar(3)
