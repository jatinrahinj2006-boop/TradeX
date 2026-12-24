"""Version-one storage contract. No provider, database or lifecycle operations."""
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from hmac import compare_digest
from itertools import pairwise
import json
from typing import Literal, Self

from pydantic import TypeAdapter, model_validator

from app.data.availability import _MESSAGES
from app.data.coverage import CategoryValidationResult, MacroCoverage, MarketCoverage, NewsCoverage
from app.data.duplicates import _identity, _macro_family, _payload
from app.data.portfolio_validation import SnapshotCheck, _check_snapshot
from app.data.quality_service import DataQualityServiceResult
from app.data.registry import Category
from app.schemas.ingestion import Contract
from app.schemas.macro import MacroObservation
from app.schemas.market import MarketBar
from app.schemas.news import NewsEvent
from app.schemas.portfolio import PortfolioSnapshot
from app.schemas.quality import IssueCode, QualityIssue
from app.schemas.research import ResearchRun
from app.schemas.research_data import ResearchDataContext

SCHEMA_VERSION = 1
_SNAPSHOT_CHECK = TypeAdapter(SnapshotCheck)


class ResearchSnapshotNotFound(LookupError):
    pass


class ResearchSnapshotInvalid(ValueError):
    pass


class UnsupportedSnapshotVersion(ResearchSnapshotInvalid):
    pass


@dataclass(frozen=True, slots=True)
class StoredResearchSnapshot:
    run: ResearchRun
    schema_version: int
    payload: bytes
    payload_sha256: bytes
    created_at: datetime


def _require(condition: bool) -> None:
    if not condition:
        raise ResearchSnapshotInvalid("Inconsistent research snapshot")


def _check_category(category, result, records, report, window, optional):
    """Reconcile the three reporting stages without resolving observations again."""
    resolution = result.resolution
    original = resolution.availability_report
    _require(original.category == resolution.report.category == result.report.category == category)
    _require(result.report == report and not result.validation_exclusions)
    _require(result.usable_records == records)
    # Decimal equality alone ignores changes to the stored scale.
    _require([r.model_dump_json() for r in records] ==
             [r.model_dump_json() for r in resolution.records])
    counts = original.counts
    _require(counts.received == counts.accepted + counts.future_excluded + counts.before_window_excluded)
    _require(Counter(i.code for i in original.issues) == Counter({
        IssueCode.FUTURE_OBSERVATION: counts.future_excluded,
        IssueCode.OUTSIDE_WINDOW: counts.before_window_excluded,
    }))
    _require(all(i.subject is None and i.message == _MESSAGES[i.code] for i in original.issues))
    _require(counts.accepted == len(records) + len(resolution.exclusions))
    order = [(r.available_at, r.source_id, r.source_reference, r.revision_number) for r in records]
    _require(order == sorted(order))

    retained = {_identity(row): row for row in records}
    _require(len(retained) == len(records))
    issues = list(original.issues)
    totals = counts.model_dump()
    totals["accepted"] = len(records)
    for exclusion in resolution.exclusions:
        row = exclusion.record
        _require(window.range_start <= row.available_at <= window.as_of)
        if exclusion.counter == "superseded_revisions":
            _require(category == Category.MACRO and exclusion.code == IssueCode.SUPERSEDED_REVISION)
            _require(_identity(row) not in retained)
            retained[_identity(row)] = row
        else:
            _require(exclusion.counter == "duplicates" and exclusion.code == IssueCode.DUPLICATE_RECORD)
        totals[exclusion.counter] += 1
        issues.append(QualityIssue(code=exclusion.code, message=exclusion.reason))

    references = set()
    for row in retained.values():
        ref = row.source_id, row.source_reference, row.revision_number
        _require(ref not in references)
        references.add(ref)
    for exclusion in resolution.exclusions:
        if exclusion.counter == "duplicates":
            winner = retained.get(_identity(exclusion.record))
            _require(winner is not None and winner.ingested_at <= exclusion.record.ingested_at
                     and _payload(winner) == _payload(exclusion.record))
    _require(resolution.report.counts.model_dump() == totals)
    _require(Counter(resolution.report.issues) == Counter(issues))
    _require(report.counts == resolution.report.counts)
    _require(Counter(report.issues) == Counter(issues) + Counter(
        QualityIssue(code=IssueCode.MISSING_OPTIONAL_INDICATOR, subject=name,
                     message="No selected release in the requested window.") for name in optional
    ))


def _check_macro(rows, result, request):
    present = {r.indicator_code for r in rows}
    missing = set(request.indicators) - present
    _require(missing <= set(request.policy.optional_indicators))
    _require(result.diagnostics == MacroCoverage(tuple(sorted(present)), (), tuple(sorted(missing))))
    _require(len({r.region for r in rows}) <= 1)
    families = {_macro_family(row): [row] for row in rows}
    _require(len(families) == len(rows))
    for item in result.resolution.exclusions:
        if item.counter == "superseded_revisions":
            history = families.get(_macro_family(item.record))
            _require(history is not None and item.record.revision_number < history[0].revision_number)
            history.append(item.record)
    for history in families.values():
        for earlier, later in pairwise(sorted(history, key=lambda r: r.revision_number)):
            _require(earlier.unit == later.unit and earlier.available_at <= later.available_at
                     and earlier.released_at <= later.released_at)


class ResearchContextSnapshot(Contract):
    """Persist the shared request and aggregate report once, inside the bundle."""
    schema_version: Literal[1]
    context: ResearchDataContext
    market: CategoryValidationResult[MarketBar, tuple[MarketCoverage, ...]]
    news: CategoryValidationResult[NewsEvent, NewsCoverage]
    macro: CategoryValidationResult[MacroObservation, MacroCoverage]
    portfolio: CategoryValidationResult[PortfolioSnapshot, tuple[SnapshotCheck, ...]]

    def matches_run(self, run: ResearchRun) -> bool:
        request = self.context.bundle.request
        return (self.context.run_id == run.run_id and self.context.context_version == run.context_version
                and self.context.objective == run.objective and request.timeframe == run.timeframe
                and request.instruments == tuple(sorted(run.universe)))

    @property
    def quality(self) -> DataQualityServiceResult:
        bundle = self.context.bundle
        return DataQualityServiceResult(bundle.request, bundle.quality_report, self.market,
                                        self.news, self.macro, self.portfolio, bundle)

    @model_validator(mode="after")
    def reconcile(self) -> Self:
        bundle = self.context.bundle
        request = bundle.request
        _require(bundle.quality_report.research_ready)
        _check_macro(bundle.macro, self.macro, request)
        for report in bundle.quality_report.categories:
            name = report.category.value.lower()
            optional = self.macro.diagnostics.missing_optional if report.category == Category.MACRO else ()
            _check_category(report.category, getattr(self, name), getattr(bundle, name),
                            report, request.window, optional)

        intervals = {name: set() for name in request.instruments}
        for row in bundle.market:
            intervals[row.instrument].add((row.bar_open_at, row.bar_close_at))
        _require(tuple(d.instrument for d in self.market.diagnostics) == request.instruments)
        _require(len({d.expected is None for d in self.market.diagnostics}) == 1)
        for d in self.market.diagnostics:
            actual = intervals[d.instrument]
            _require(d.observed == tuple(sorted(actual)) and not d.gaps)
            if d.expected is None:
                _require(bool(actual) and d.covered is None and not d.unexpected)
            else:
                _require(d.unexpected == tuple(sorted(set(d.unexpected))))
                _require(set(d.unexpected) <= actual)
                # Ready snapshots have no gaps. Only covered intervals belong
                # to the due schedule, so unexpected observations may overlap.
                due = sorted(actual.difference(d.unexpected))
                _require(d.covered == d.expected == len(due))
                _require(all(previous[1] <= current[0] for previous, current in pairwise(due)))

        names = set(request.instruments)
        covered = names & {name for row in bundle.news for name in row.instruments}
        times = [r.available_at for r in bundle.news]
        _require(self.news.diagnostics == NewsCoverage(
            len(times), sum(not r.instruments for r in bundle.news), tuple(sorted(covered)),
            tuple(sorted(names - covered)), min(times, default=None), max(times, default=None),
        ))
        _require(len(self.portfolio.diagnostics) == len(bundle.portfolio))
        for row, check in zip(bundle.portfolio, self.portfolio.diagnostics):
            # JSON mode compares Decimal strings, including scale, for both
            # the position calculations and NAV totals as well as the snapshot.
            recalculated = _check_snapshot(row, request.policy)
            _require(not check.issues and
                     _SNAPSHOT_CHECK.dump_json(check) == _SNAPSHOT_CHECK.dump_json(recalculated))
        return self


def build_research_snapshot(
    context: ResearchDataContext, quality: DataQualityServiceResult,
) -> ResearchContextSnapshot:
    bundle = context.bundle
    _require(quality.bundle is bundle and quality.report == bundle.quality_report
             and quality.request == bundle.request and quality.research_ready)
    return ResearchContextSnapshot(
        schema_version=SCHEMA_VERSION, context=context, market=quality.market, news=quality.news,
        macro=quality.macro, portfolio=quality.portfolio,
    )


def snapshot_digest(payload: bytes) -> bytes:
    return sha256(payload).digest()


def serialize_snapshot(snapshot: ResearchContextSnapshot) -> bytes:
    if type(snapshot.schema_version) is not int or snapshot.schema_version != SCHEMA_VERSION:
        raise UnsupportedSnapshotVersion("Unsupported snapshot format")
    try:
        data = snapshot.model_dump(mode="json", exclude_computed_fields=True, warnings="error")
        return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                          allow_nan=False).encode("utf-8")
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise ResearchSnapshotInvalid("Snapshot serialization failed") from None


def _reject_number(value: str):
    raise ResearchSnapshotInvalid("Only integers and exact decimal strings are supported")


def deserialize_snapshot(
    payload: bytes, payload_sha256: bytes, *, schema_version: int = SCHEMA_VERSION,
) -> ResearchContextSnapshot:
    if type(schema_version) is not int or schema_version != SCHEMA_VERSION:
        raise UnsupportedSnapshotVersion("Unsupported snapshot format")
    if not isinstance(payload, bytes) or not isinstance(payload_sha256, bytes):
        raise ResearchSnapshotInvalid("Missing snapshot bytes")
    if not compare_digest(snapshot_digest(payload), payload_sha256):
        raise ResearchSnapshotInvalid("Snapshot checksum mismatch")
    try:
        data = json.loads(payload.decode("utf-8"), parse_float=_reject_number, parse_constant=_reject_number)
        _require(isinstance(data, dict) and type(data.get("schema_version")) is int)
        if data["schema_version"] != schema_version:
            raise UnsupportedSnapshotVersion("Unsupported snapshot format")
        snapshot = ResearchContextSnapshot.model_validate(data)
        # Reject duplicate keys, extra dataclass fields, implicit defaults and coerced types.
        _require(serialize_snapshot(snapshot) == payload)
        return snapshot
    except UnsupportedSnapshotVersion:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, RecursionError):
        raise ResearchSnapshotInvalid("Malformed or inconsistent research snapshot") from None
