"""Offline category coverage over one historical resolution per request."""
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from decimal import Context, Decimal, ROUND_HALF_EVEN
from itertools import groupby, pairwise
from typing import Self
from uuid import UUID

from pydantic import Field, TypeAdapter, field_validator, model_validator

from app.data import availability, duplicates, revisions
from app.data.duplicates import Exclusion, ResolutionResult
from app.data.normalization import RawRecord
from app.schemas.ingestion import Contract, DataWindow, Label, Observation, Timestamp
from app.schemas.macro import MacroObservation
from app.schemas.market import MarketBar
from app.schemas.news import NewsEvent
from app.schemas.quality import (
    CategoryQualityReport, IssueCode, QualityCounts, QualityIssue, QualityPolicy, QualityStatus,
)

_LABEL = TypeAdapter(Label)
_NAMES = TypeAdapter(tuple[Label, ...])
_SOURCE = TypeAdapter(UUID)


def _names(values: Iterable[str]) -> tuple[str, ...]:
    names = tuple(sorted(set(_NAMES.validate_python(values))))
    if not names:
        raise ValueError("At least one name is required")
    return names


def _source(rows: tuple[Observation, ...], requested: UUID | str | None) -> UUID | None:
    if requested is not None:
        return _SOURCE.validate_python(requested)
    sources = {row.source_id for row in rows}
    if len(sources) > 1:
        raise ValueError("Specify source_id for multiple sources")
    return next(iter(sources), None)


def _mismatch(row: Observation, source: UUID | None) -> QualityIssue | None:
    if row.source_id != source:
        return QualityIssue(code=IssueCode.SOURCE_MISMATCH, message="Unexpected source.")
    return None


@dataclass(frozen=True, slots=True)
class CategoryValidationResult[T: Observation, D]:
    resolution: ResolutionResult[T]
    diagnostics: D
    validation_exclusions: tuple[Exclusion[T], ...]
    report: CategoryQualityReport

    @property
    def usable_records(self) -> tuple[T, ...] | None:
        # Every validation exclusion blocks the category under the current policy.
        return None if self.report.status == QualityStatus.FAIL else self.resolution.records


def _finish[T: Observation, D](
    resolution: ResolutionResult[T], diagnostics: D,
    exclusions: list[Exclusion[T]], issues: list[QualityIssue],
) -> CategoryValidationResult[T, D]:
    original = resolution.report
    counts = original.counts.model_dump()
    for item in exclusions:
        counts["accepted"] -= 1
        counts[item.counter] += 1
    report = CategoryQualityReport(
        category=original.category, counts=QualityCounts(**counts),
        issues=(*original.issues, *issues),
    )
    return CategoryValidationResult(resolution, diagnostics, tuple(exclusions), report)


def _exclude[T: Observation](
    row: T, issue: QualityIssue, counter: str = "other_policy_exclusions"
) -> Exclusion[T]:
    return Exclusion(row, counter, issue.code, issue.message)


class ExpectedBar(Contract):
    """Calendar supplied by the caller. Contains no observed financial values."""
    instrument: Label
    timeframe: Label = Field(max_length=50)
    bar_open_at: Timestamp
    bar_close_at: Timestamp
    expected_available_at: Timestamp

    @field_validator("bar_open_at", "bar_close_at", "expected_available_at", mode="before")
    @classmethod
    def check_precision(cls, value: object) -> object:
        availability._check_precision(value)
        return value

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if not self.bar_open_at < self.bar_close_at <= self.expected_available_at:
            raise ValueError("Expected open < close <= availability")
        return self


type Interval = tuple[datetime, datetime]


@dataclass(frozen=True, slots=True)
class MarketCoverage:
    instrument: str
    observed: tuple[Interval, ...]
    expected: int | None
    covered: int | None
    gaps: tuple[tuple[ExpectedBar, ...], ...]
    unexpected: tuple[Interval, ...]

    @property
    def ratio(self) -> Decimal | None:
        """Six decimal places, half-even. Decisions always use integer counts."""
        if not self.expected or self.covered is None:
            return None
        # Counts are bounded by Python collection sizes. Retain guard digits
        # for the closest possible rational to a six-place rounding boundary.
        context = Context(prec=2 * len(str(self.expected)) + 10, rounding=ROUND_HALF_EVEN)
        ratio = context.divide(Decimal(self.covered), Decimal(self.expected))
        return context.quantize(ratio, Decimal("0.000001"))


def _schedule(
    entries: Iterable[ExpectedBar | RawRecord], names: tuple[str, ...],
    timeframe: str, bounds: DataWindow,
) -> dict[str, list[ExpectedBar]]:
    schedule = {name: [] for name in names}
    for entry in entries:
        slot = ExpectedBar.model_validate(dict(entry) if isinstance(entry, ExpectedBar) else entry)
        if slot.instrument not in schedule or slot.timeframe != timeframe:
            raise ValueError("Expected bar outside requested instruments or timeframe")
        schedule[slot.instrument].append(slot)
    for name, slots in schedule.items():
        slots.sort(key=lambda s: s.bar_open_at)
        if any(a.bar_close_at > b.bar_open_at for a, b in pairwise(slots)):
            raise ValueError("Duplicate or overlapping expected bars")
        schedule[name] = [s for s in slots if bounds.range_start <= s.expected_available_at <= bounds.as_of]
    return schedule


def _interval(bar: ExpectedBar | MarketBar) -> Interval:
    return bar.bar_open_at, bar.bar_close_at


def evaluate_market_coverage(
    records: Iterable[MarketBar | RawRecord], window: DataWindow | RawRecord, *,
    instruments: Iterable[str], timeframe: str,
    expected_bars: Iterable[ExpectedBar | RawRecord] | None = None,
    source_id: UUID | str | None = None, adjustment_type: str = "RAW",
) -> CategoryValidationResult[MarketBar, tuple[MarketCoverage, ...]]:
    """Without an explicit schedule only instrument presence can be assessed."""
    names = _names(instruments)
    timeframe = _LABEL.validate_python(timeframe)
    if len(timeframe) > 50:
        raise ValueError("Timeframe exceeds 50 characters")
    adjustment_type = _LABEL.validate_python(adjustment_type)
    bounds = availability._validated_window(window)
    schedule = None if expected_bars is None else _schedule(expected_bars, names, timeframe, bounds)
    batch = duplicates.resolve_market_bars(records, bounds)
    source = _source(batch.records, source_id)
    observed = {name: set() for name in names}
    issues, excluded, diagnostics = [], [], []
    for row in batch.records:
        issue = _mismatch(row, source)
        if issue is None:
            if row.instrument not in observed:
                issue = QualityIssue(code=IssueCode.UNEXPECTED_INSTRUMENT,
                                     message="Unexpected instrument.", subject=row.instrument)
            elif row.timeframe != timeframe:
                issue = QualityIssue(code=IssueCode.TIMEFRAME_MISMATCH,
                                     message="Unexpected timeframe.", subject=row.instrument)
            elif row.adjustment_type != adjustment_type:
                issue = QualityIssue(code=IssueCode.INVALID_RECORD,
                                     message="Unexpected adjustment type.", subject=row.instrument)
        if issue:
            issues.append(issue)
            excluded.append(_exclude(row, issue))
        else:
            observed[row.instrument].add(_interval(row))

    for name, actual in observed.items():
        slots = None if schedule is None else schedule[name]
        if not actual and (slots is None or slots):
            issues.append(QualityIssue(code=IssueCode.MISSING_INSTRUMENT, subject=name,
                                       message="No matching market bars."))
        intervals = tuple(sorted(actual))
        if slots is None:
            diagnostics.append(MarketCoverage(name, intervals, None, None, (), ()))
            continue
        due = {_interval(s) for s in slots}
        gaps = tuple(tuple(group) for missing, group in groupby(
            slots, key=lambda s: _interval(s) not in actual
        ) if missing)
        for gap in gaps:
            issues.append(QualityIssue(
                code=IssueCode.MISSING_MARKET_BAR, subject=name,
                message=f"Missing {len(gap)} expected bar(s) from {gap[0].bar_open_at.isoformat()} "
                        f"through {gap[-1].bar_close_at.isoformat()}.",
            ))
        diagnostics.append(MarketCoverage(name, intervals, len(due), len(actual & due),
                                          gaps, tuple(sorted(actual - due))))
    return _finish(batch, tuple(diagnostics), excluded, issues)


@dataclass(frozen=True, slots=True)
class NewsCoverage:
    events: int
    unscoped: int
    with_news: tuple[str, ...]
    without_news: tuple[str, ...]
    earliest_available_at: datetime | None
    latest_available_at: datetime | None


def evaluate_news_coverage(
    records: Iterable[NewsEvent | RawRecord], window: DataWindow | RawRecord, *,
    instruments: Iterable[str] | None = None, source_id: UUID | str | None = None,
) -> CategoryValidationResult[NewsEvent, NewsCoverage]:
    """General events are usable but imply no instrument-specific coverage."""
    requested = None if instruments is None else set(_names(instruments))
    batch = duplicates.resolve_news_events(records, window)
    source = _source(batch.records, source_id)
    excluded, issues, times = [], [], []
    covered = set()
    unscoped = 0
    for row in batch.records:
        issue = _mismatch(row, source)
        if not issue and requested is not None and row.instruments and requested.isdisjoint(row.instruments):
            issue = QualityIssue(code=IssueCode.UNEXPECTED_INSTRUMENT,
                                 message="Event outside requested instruments.")
        if issue:
            issues.append(issue)
            excluded.append(_exclude(row, issue))
            continue
        times.append(row.available_at)
        unscoped += not row.instruments
        covered.update(row.instruments)
    if requested is not None:
        covered &= requested
    diagnostics = NewsCoverage(
        len(times), unscoped, tuple(sorted(covered)), tuple(sorted((requested or set()) - covered)),
        min(times, default=None), max(times, default=None),
    )
    return _finish(batch, diagnostics, excluded, issues)


@dataclass(frozen=True, slots=True)
class MacroCoverage:
    present: tuple[str, ...]
    missing_required: tuple[str, ...]
    missing_optional: tuple[str, ...]


def evaluate_macro_coverage(
    records: Iterable[MacroObservation | RawRecord], window: DataWindow | RawRecord, *,
    indicators: Iterable[str], policy: QualityPolicy = QualityPolicy(),
    region: str | None = None, source_id: UUID | str | None = None,
) -> CategoryValidationResult[MacroObservation, MacroCoverage]:
    """Only selected historical releases can establish indicator presence."""
    requested = set(_names(indicators))
    policy = QualityPolicy.model_validate(dict(policy) if isinstance(policy, QualityPolicy) else policy)
    optional = set(policy.optional_indicators)
    batch = revisions.select_macro_revisions(records, window)
    source = _source(batch.records, source_id)
    if region is None:
        regions = {r.region for r in batch.records if r.source_id == source}
        if len(regions) > 1:
            raise ValueError("Specify region for multiple regions")
    else:
        region = _LABEL.validate_python(region)
    excluded, issues = [], []
    present = set()
    for row in batch.records:
        issue = _mismatch(row, source)
        if not issue and ((region is not None and row.region != region)
                          or row.indicator_code not in requested):
            issue = QualityIssue(code=IssueCode.INVALID_RECORD, subject=row.indicator_code,
                                 message="Indicator or region outside requested scope.")
        if issue:
            issues.append(issue)
            excluded.append(_exclude(row, issue))
        else:
            present.add(row.indicator_code)
    missing = requested - present
    for name in sorted(missing):
        issues.append(QualityIssue(
            code=IssueCode.MISSING_OPTIONAL_INDICATOR if name in optional else IssueCode.MISSING_INDICATOR,
            subject=name, message="No selected release in the requested window.",
        ))
    diagnostics = MacroCoverage(tuple(sorted(present)), tuple(sorted(missing - optional)),
                                tuple(sorted(missing & optional)))
    return _finish(batch, diagnostics, excluded, issues)
