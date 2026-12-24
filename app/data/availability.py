"""Point-in-time eligibility for individual observations, before full normalization."""
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
import re

from pydantic import TypeAdapter

from app.data import normalization
from app.data.normalization import RawRecord
from app.data.registry import Category
from app.schemas.ingestion import DataWindow, Observation, Timestamp
from app.schemas.macro import MacroObservation
from app.schemas.market import MarketBar
from app.schemas.news import NewsEvent
from app.schemas.portfolio import PortfolioSnapshot
from app.schemas.quality import CategoryQualityReport, IssueCode, QualityCounts, QualityIssue

_TIMESTAMP = TypeAdapter(Timestamp)
_SUB_MICROSECOND = re.compile(r"[.,]\d{7}")


class AvailabilityStatus(StrEnum):
    ELIGIBLE = "ELIGIBLE"
    BEFORE_WINDOW = "BEFORE_WINDOW"
    FUTURE = "FUTURE"
    MISSING = "MISSING"
    INVALID = "INVALID"


def _check_precision(value: object) -> None:
    # datetime truncation could move an observation across an inclusive boundary.
    if isinstance(value, str) and _SUB_MICROSECOND.search(value):
        raise ValueError("Timestamp precision exceeds microseconds")


def _validated_window(window: DataWindow | RawRecord) -> DataWindow:
    # Revalidate even model instances, including unchecked copies, before iteration.
    values = dict(window) if isinstance(window, DataWindow) else window
    if isinstance(values, Mapping):
        for field in ("range_start", "as_of"):
            _check_precision(values.get(field))
    return DataWindow.model_validate(values)


def _classify(record: Observation | RawRecord, window: DataWindow) -> AvailabilityStatus:
    if isinstance(record, Mapping):
        raw = record.get("available_at")
    elif isinstance(record, Observation):
        raw = getattr(record, "available_at", None)
    else:
        return AvailabilityStatus.INVALID

    if raw is None:
        return AvailabilityStatus.MISSING
    try:
        _check_precision(raw)
        available = _TIMESTAMP.validate_python(raw)
    except (ValueError, TypeError, OverflowError):
        return AvailabilityStatus.INVALID
    if available < window.range_start:
        return AvailabilityStatus.BEFORE_WINDOW
    if available > window.as_of:
        return AvailabilityStatus.FUTURE
    return AvailabilityStatus.ELIGIBLE


def classify_availability(
    record: Observation | RawRecord, window: DataWindow | RawRecord
) -> AvailabilityStatus:
    """Inspect only available_at. Category validation follows eligibility."""
    return _classify(record, _validated_window(window))


@dataclass(frozen=True, slots=True)
class AvailabilityResult[T: Observation]:
    """Intermediate observations only. A failed report remains blocking."""
    records: tuple[T, ...]
    report: CategoryQualityReport


_MESSAGES = {
    IssueCode.FUTURE_OBSERVATION: "Observation available after cutoff.",
    IssueCode.OUTSIDE_WINDOW: "Observation available before window start.",
    IssueCode.MISSING_AVAILABILITY: "Missing availability timestamp.",
    IssueCode.INVALID_TIMESTAMP: "Invalid availability timestamp.",
    IssueCode.UNSUPPORTED_DATA_MODE: "Unsupported observation mode.",
    IssueCode.INVALID_RECORD: "Invalid observation.",
}
_EXCLUSIONS = {
    AvailabilityStatus.FUTURE: IssueCode.FUTURE_OBSERVATION,
    AvailabilityStatus.BEFORE_WINDOW: IssueCode.OUTSIDE_WINDOW,
    AvailabilityStatus.MISSING: IssueCode.MISSING_AVAILABILITY,
    AvailabilityStatus.INVALID: IssueCode.INVALID_TIMESTAMP,
}


_EVENT_TIME = {
    Category.MARKET: "bar_close_at",
    Category.NEWS: "published_at",
    Category.MACRO: "released_at",
    Category.PORTFOLIO: "as_of",
}


def _filter[T: Observation](
    records: Iterable[T | RawRecord],
    window: DataWindow | RawRecord,
    category: Category,
    normalize: Callable[[T | RawRecord], T],
) -> AvailabilityResult[T]:
    bounds = _validated_window(window)
    accepted: list[T] = []
    rejected: list[IssueCode] = []
    for record in records:
        status = _classify(record, bounds)
        if status != AvailabilityStatus.ELIGIBLE:
            rejected.append(_EXCLUSIONS[status])
            continue

        try:
            # Only inspect category timestamps after the availability gate.
            if isinstance(record, Mapping):
                _check_precision(record.get(_EVENT_TIME[category]))
                if category == Category.MARKET:
                    _check_precision(record.get("bar_open_at"))
                mode = record.get("data_mode")
            else:
                mode = getattr(record, "data_mode", None)
            if mode is not None and mode != bounds.data_mode:
                rejected.append(IssueCode.UNSUPPORTED_DATA_MODE)
                continue
            item = normalize(record)
        except (ValueError, TypeError, OverflowError):
            # Never include raw validation exceptions or provider payloads in reports.
            rejected.append(IssueCode.INVALID_RECORD)
            continue
        accepted.append(item)

    future = rejected.count(IssueCode.FUTURE_OBSERVATION)
    before = rejected.count(IssueCode.OUTSIDE_WINDOW)
    counts = QualityCounts(
        received=len(accepted) + len(rejected),
        accepted=len(accepted),
        future_excluded=future,
        before_window_excluded=before,
        invalid=len(rejected) - future - before,
    )
    report = CategoryQualityReport(
        category=category,
        counts=counts,
        issues=tuple(QualityIssue(code=code, message=_MESSAGES[code]) for code in rejected),
    )
    # JSON is only a deterministic tie-breaker. Keep all rows and original Decimals.
    accepted.sort(key=lambda row: (
        row.available_at, row.source_id, row.source_reference, row.revision_number,
        row.model_dump_json(),
    ))
    return AvailabilityResult(tuple(accepted), report)


def filter_market_bars(
    records: Iterable[MarketBar | RawRecord], window: DataWindow | RawRecord
) -> AvailabilityResult[MarketBar]:
    return _filter(records, window, Category.MARKET, normalization.normalize_market_bar)


def filter_news_events(
    records: Iterable[NewsEvent | RawRecord], window: DataWindow | RawRecord
) -> AvailabilityResult[NewsEvent]:
    return _filter(records, window, Category.NEWS, normalization.normalize_news_event)


def filter_macro_observations(
    records: Iterable[MacroObservation | RawRecord], window: DataWindow | RawRecord
) -> AvailabilityResult[MacroObservation]:
    return _filter(records, window, Category.MACRO, normalization.normalize_macro_observation)


def filter_portfolio_snapshots(
    records: Iterable[PortfolioSnapshot | RawRecord], window: DataWindow | RawRecord
) -> AvailabilityResult[PortfolioSnapshot]:
    return _filter(records, window, Category.PORTFOLIO, normalization.normalize_portfolio_snapshot)
