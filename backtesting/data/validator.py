"""OHLCV validation and provenance snapshot creation."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from datetime import datetime

import numpy as np
import pandas as pd

from ..exceptions import DataValidationError
from ..models import GapPolicy
from .calendar import TradingCalendar, resolve_calendar
from .snapshot import DataGap, DataSnapshot

VALIDATOR_VERSION = "1.0"

ALLOWED_TIMESTAMP_UNITS = {"D", "h", "m", "s", "ms", "us", "ns"}

REQUIRED_COLUMNS = ("timestamp", "open", "high", "low", "close", "volume")
PRICE_COLUMNS = ("open", "high", "low", "close")
NUMERIC_COLUMNS = ("open", "high", "low", "close", "volume")


@dataclass(frozen=True)
class ValidatedMarketData:
    """Validated, canonical OHLCV data plus provenance."""

    symbol: str
    frame: pd.DataFrame
    snapshot: DataSnapshot
    bar_interval: pd.Timedelta | None


def _canonical_hash(frame: pd.DataFrame, symbol: str) -> str:
    digest = hashlib.sha256()
    digest.update(b"tradex-ohlcv-v1\0")
    digest.update(symbol.encode("utf-8"))
    timestamps = frame["timestamp"].to_numpy(dtype="datetime64[ns]").astype("<i8")
    digest.update(timestamps.tobytes())
    for column in NUMERIC_COLUMNS:
        values = np.asarray(frame[column].to_numpy(dtype="<f8"), dtype="<f8")
        digest.update(values.tobytes())
    return digest.hexdigest()


def _python_datetime(value: pd.Timestamp) -> datetime:
    return value.to_pydatetime()


def validate_market_data(
    data: pd.DataFrame,
    symbol: str,
    *,
    gap_policy: GapPolicy = GapPolicy.WARN,
    gap_factor: float = 2.0,
    calendar: str | TradingCalendar | None = None,
    timestamp_unit: str | None = None,
) -> ValidatedMarketData:
    """Validate OHLCV input and return canonical data with a provenance snapshot.

    The validator does not sort rows and never fills missing values or gaps. Any
    structural problem raises :class:`DataValidationError`. Gaps are recorded in
    the snapshot; depending on ``gap_policy`` they are either returned for warning
    generation or cause a validation failure.

    Timestamps are normalized to UTC and explicitly quantized to microseconds so
    Python datetimes in bars/snapshots preserve the same precision as the
    canonical hash. Numeric timestamp columns require an explicit
    ``timestamp_unit``; they are never silently interpreted as nanoseconds.
    """

    if not isinstance(data, pd.DataFrame):
        raise DataValidationError("market data must be a pandas DataFrame")
    if not isinstance(symbol, str) or not symbol.strip():
        raise DataValidationError("symbol must be a non-empty string")
    if not isinstance(gap_policy, GapPolicy):
        raise DataValidationError("gap_policy must be a GapPolicy value")
    if not isinstance(gap_factor, (int, float)) or isinstance(gap_factor, bool):
        raise DataValidationError("gap_factor must be a number")
    if not math.isfinite(float(gap_factor)) or gap_factor <= 1.0:
        raise DataValidationError("gap_factor must be finite and greater than 1")
    if timestamp_unit is not None:
        if not isinstance(timestamp_unit, str) or timestamp_unit not in ALLOWED_TIMESTAMP_UNITS:
            raise DataValidationError(
                "timestamp_unit must be one of: "
                + ", ".join(sorted(ALLOWED_TIMESTAMP_UNITS))
            )
    try:
        resolved_calendar = resolve_calendar(calendar)
    except (TypeError, ValueError) as exc:
        raise DataValidationError(str(exc)) from exc

    if data.empty:
        raise DataValidationError("market data is empty")

    missing_columns = [column for column in REQUIRED_COLUMNS if column not in data.columns]
    if missing_columns:
        raise DataValidationError(
            f"market data is missing required columns: {', '.join(missing_columns)}"
        )
    duplicate_columns = [
        column for column in REQUIRED_COLUMNS if list(data.columns).count(column) > 1
    ]
    if duplicate_columns:
        raise DataValidationError(
            f"duplicate required column(s) detected: {', '.join(duplicate_columns)}"
        )

    frame = data.loc[:, list(REQUIRED_COLUMNS)].copy()

    raw_timestamps = frame["timestamp"]
    is_bool_timestamp = pd.api.types.is_bool_dtype(raw_timestamps.dtype) or any(
        isinstance(value, bool) for value in raw_timestamps
    )
    if is_bool_timestamp:
        raise DataValidationError("timestamp column must not contain boolean values")
    is_numeric_timestamp = pd.api.types.is_numeric_dtype(raw_timestamps.dtype)
    if is_numeric_timestamp and timestamp_unit is None:
        raise DataValidationError(
            "numeric timestamp columns require an explicit timestamp_unit "
            "(one of: " + ", ".join(sorted(ALLOWED_TIMESTAMP_UNITS)) + ")"
        )
    if timestamp_unit is not None and not is_numeric_timestamp:
        raise DataValidationError(
            "timestamp_unit may only be supplied when the timestamp column is numeric"
        )

    try:
        if is_numeric_timestamp:
            timestamps = pd.to_datetime(
                frame["timestamp"],
                unit=timestamp_unit,
                utc=True,
                errors="raise",
            )
        else:
            timestamps = pd.to_datetime(frame["timestamp"], utc=True, errors="raise")
    except Exception as exc:  # pragma: no cover - exact pandas exception types vary
        raise DataValidationError(f"timestamp column cannot be parsed as datetimes: {exc}") from exc
    if timestamps.isna().any():
        bad_positions = timestamps.index[timestamps.isna()].tolist()
        raise DataValidationError(f"timestamp contains missing/NaT values at rows {bad_positions[:5]}")

    # Python datetimes have microsecond precision; quantize explicitly before
    # checking uniqueness so timestamp identity is consistent everywhere.
    timestamps = timestamps.dt.floor("us")
    if timestamps.duplicated().any():
        duplicate_timestamps = timestamps[timestamps.duplicated(keep=False)]
        examples = [ts.isoformat() for ts in duplicate_timestamps.iloc[:5]]
        raise DataValidationError(f"duplicate timestamps detected: {examples}")
    if not timestamps.is_monotonic_increasing:
        bad_rows = [
            int(index)
            for index, delta in enumerate(timestamps.diff().iloc[1:], start=1)
            if delta <= pd.Timedelta(0)
        ]
        raise DataValidationError(
            f"timestamps must be strictly increasing; offending rows: {bad_rows[:5]}"
        )

    frame["timestamp"] = timestamps

    for column in NUMERIC_COLUMNS:
        raw_column = frame[column]
        if pd.api.types.is_bool_dtype(raw_column.dtype) or any(
            isinstance(value, bool) for value in raw_column
        ):
            raise DataValidationError(f"{column} column must not contain boolean values")
        try:
            values = pd.to_numeric(frame[column], errors="raise").astype(float)
        except Exception as exc:
            raise DataValidationError(f"{column} column must contain numeric values: {exc}") from exc
        array = values.to_numpy(dtype=float, copy=True)
        if not np.isfinite(array).all():
            bad_rows = np.flatnonzero(~np.isfinite(array)).tolist()
            raise DataValidationError(
                f"{column} contains missing or non-finite values at rows {bad_rows[:5]}"
            )
        frame[column] = array

    open_ = frame["open"].to_numpy(dtype=float)
    high = frame["high"].to_numpy(dtype=float)
    low = frame["low"].to_numpy(dtype=float)
    close = frame["close"].to_numpy(dtype=float)
    volume = frame["volume"].to_numpy(dtype=float)

    for column, values in zip(PRICE_COLUMNS, (open_, high, low, close)):
        if (values <= 0).any():
            bad_rows = np.flatnonzero(values <= 0).tolist()
            raise DataValidationError(f"{column} must be positive; invalid rows: {bad_rows[:5]}")

    if (volume < 0).any():
        bad_rows = np.flatnonzero(volume < 0).tolist()
        raise DataValidationError(f"volume must be non-negative; invalid rows: {bad_rows[:5]}")

    invalid_high = (high < np.maximum.reduce([open_, close, low]))
    if invalid_high.any():
        bad_rows = np.flatnonzero(invalid_high).tolist()
        raise DataValidationError(
            f"high must be >= open, close, and low; invalid rows: {bad_rows[:5]}"
        )

    invalid_low = (low > np.minimum.reduce([open_, close, high]))
    if invalid_low.any():
        bad_rows = np.flatnonzero(invalid_low).tolist()
        raise DataValidationError(
            f"low must be <= open, close, and high; invalid rows: {bad_rows[:5]}"
        )

    frame = frame.reset_index(drop=True)
    timestamps = frame["timestamp"]

    gaps: list[DataGap] = []
    bar_interval: pd.Timedelta | None = None
    bar_interval_seconds: float | None = None
    if len(frame) > 1:
        deltas = timestamps.diff().iloc[1:]
        median_delta = deltas.median()
        if pd.isna(median_delta) or median_delta <= pd.Timedelta(0):
            raise DataValidationError("could not infer a positive bar interval")
        bar_interval = median_delta
        bar_interval_seconds = float(median_delta.total_seconds())
        threshold = median_delta * float(gap_factor)
        for row_index in range(1, len(timestamps)):
            previous_timestamp = timestamps.iloc[row_index - 1]
            next_timestamp = timestamps.iloc[row_index]
            delta = next_timestamp - previous_timestamp
            # Boundary equality must be detected: with gap_factor=2 a single
            # missing interval has delta == 2 * median_delta.
            if delta < threshold:
                continue
            missing = resolved_calendar.missing_intervals(
                _python_datetime(previous_timestamp),
                _python_datetime(next_timestamp),
                bar_interval_seconds,
            )
            if missing <= 0:
                continue
            delta_seconds = float(delta.total_seconds())
            gaps.append(
                DataGap(
                    previous_timestamp=_python_datetime(previous_timestamp),
                    next_timestamp=_python_datetime(next_timestamp),
                    delta_seconds=delta_seconds,
                    expected_interval_seconds=bar_interval_seconds,
                    missing_intervals=missing,
                )
            )

    if gaps and gap_policy is GapPolicy.RAISE:
        first = gaps[0]
        raise DataValidationError(
            "market data contains gaps and gap_policy is 'raise': "
            f"{len(gaps)} gap(s) detected; first gap {first.previous_timestamp.isoformat()} "
            f"to {first.next_timestamp.isoformat()}"
        )

    snapshot = DataSnapshot(
        symbol=symbol.strip(),
        row_count=len(frame),
        start_timestamp=_python_datetime(timestamps.iloc[0]),
        end_timestamp=_python_datetime(timestamps.iloc[-1]),
        columns=tuple(REQUIRED_COLUMNS),
        timezone="UTC",
        sha256=_canonical_hash(frame, symbol.strip()),
        bar_interval_seconds=bar_interval_seconds,
        gaps=tuple(gaps),
        validator_version=VALIDATOR_VERSION,
    )
    return ValidatedMarketData(
        symbol=snapshot.symbol,
        frame=frame,
        snapshot=snapshot,
        bar_interval=bar_interval,
    )
