"""Resolve repeated observations only after the Phase 3C.3 availability gate."""
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from app.data import availability
from app.data.normalization import RawRecord
from app.schemas.ingestion import DataWindow, Observation
from app.schemas.macro import MacroObservation
from app.schemas.market import MarketBar
from app.schemas.news import NewsEvent
from app.schemas.portfolio import PortfolioSnapshot
from app.schemas.quality import CategoryQualityReport, IssueCode, QualityCounts, QualityIssue


@dataclass(frozen=True, slots=True)
class Exclusion[T: Observation]:
    """An eligible row removed by resolution, with its single accounting bucket."""
    record: T
    counter: str
    code: IssueCode
    reason: str


@dataclass(frozen=True, slots=True)
class ResolutionResult[T: Observation]:
    """Intermediate records only. A failed category remains blocking."""
    records: tuple[T, ...]
    exclusions: tuple[Exclusion[T], ...]
    availability_report: CategoryQualityReport
    report: CategoryQualityReport


def _result[T: Observation](
    original: CategoryQualityReport, records: Iterable[T], exclusions: Iterable[Exclusion[T]]
) -> ResolutionResult[T]:
    # Always account from the original availability report, never a partial recount.
    retained = tuple(records)
    removed = tuple(exclusions)
    counts = original.counts.model_dump()
    counts["accepted"] = len(retained)
    issues = list(original.issues)
    for item in removed:
        counts[item.counter] += 1
        issues.append(QualityIssue(code=item.code, message=item.reason))
    report = CategoryQualityReport(
        category=original.category, counts=QualityCounts(**counts), issues=tuple(issues)
    )
    return ResolutionResult(retained, removed, original, report)


def _macro_family(row: MacroObservation) -> tuple:
    # Each release may have its own source_reference.
    return (row.source_id, row.indicator_code, row.region,
            row.reference_period_start, row.reference_period_end)


def _identity(row: Observation) -> tuple:
    if isinstance(row, MarketBar):
        return (row.source_id, row.instrument, row.timeframe, row.bar_open_at,
                row.adjustment_type, row.revision_number)
    if isinstance(row, NewsEvent):
        return row.source_id, row.source_reference, row.revision_number
    if isinstance(row, MacroObservation):
        return (*_macro_family(row), row.revision_number)
    if isinstance(row, PortfolioSnapshot):
        return row.source_id, row.portfolio_reference, row.as_of, row.revision_number
    raise TypeError("Unsupported observation category")


def _payload(row: Observation) -> dict:
    # Compare native Decimal and UTC values. Ignore only ingestion time and
    # collection order, retaining multiplicity and the exact source reference.
    fields = dict(row)
    del fields["ingested_at"]
    if isinstance(row, NewsEvent):
        fields["instruments"] = Counter(row.instruments)
    elif isinstance(row, PortfolioSnapshot):
        fields["positions"] = Counter(row.positions)
    return fields


def _resolve[T: Observation](batch: availability.AvailabilityResult[T]) -> ResolutionResult[T]:
    groups = defaultdict(list)
    references = defaultdict(set)
    for row in batch.records:
        key = _identity(row)
        groups[key].append(row)
        references[row.source_id, row.source_reference, row.revision_number].add(key)

    # One reference cannot identify two observations in the same source/revision.
    collisions = {key for keys in references.values() if len(keys) > 1 for key in keys}
    retained = []
    removed = []
    for key, group in groups.items():
        expected = _payload(group[0])
        if key in collisions or any(_payload(row) != expected for row in group[1:]):
            removed.extend(Exclusion(row, "conflicts", IssueCode.CONFLICTING_RECORD,
                                     "Conflicting observation identity or payload.")
                           for row in group)
            continue

        # Availability already orders equal identities by reference and serialized
        # payload. Its stable order breaks ties in the earliest ingestion time.
        winner = min(range(len(group)), key=lambda i: group[i].ingested_at)
        retained.append(group[winner])
        removed.extend(Exclusion(row, "duplicates", IssueCode.DUPLICATE_RECORD,
                                 "Equivalent observation already retained.")
                       for i, row in enumerate(group) if i != winner)
    return _result(batch.report, retained, removed)


def resolve_market_bars(
    records: Iterable[MarketBar | RawRecord], window: DataWindow | RawRecord
) -> ResolutionResult[MarketBar]:
    return _resolve(availability.filter_market_bars(records, window))


def resolve_news_events(
    records: Iterable[NewsEvent | RawRecord], window: DataWindow | RawRecord
) -> ResolutionResult[NewsEvent]:
    return _resolve(availability.filter_news_events(records, window))


def resolve_macro_duplicates(
    records: Iterable[MacroObservation | RawRecord], window: DataWindow | RawRecord
) -> ResolutionResult[MacroObservation]:
    """Keep distinct releases for subsequent historical revision selection."""
    return _resolve(availability.filter_macro_observations(records, window))


def resolve_portfolio_snapshots(
    records: Iterable[PortfolioSnapshot | RawRecord], window: DataWindow | RawRecord
) -> ResolutionResult[PortfolioSnapshot]:
    return _resolve(availability.filter_portfolio_snapshots(records, window))
