"""Immutable quality policies and reports. No record processing or I/O."""
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Self

from pydantic import Field, computed_field, field_validator, model_validator

from app.data.registry import Category
from app.schemas.ingestion import Contract, DataWindow, Financial, Label


class QualityStatus(StrEnum):
    PASS = "PASS"
    WARNING = "WARNING"
    FAIL = "FAIL"


class IssueSeverity(StrEnum):
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"


class IssueCode(StrEnum):
    INVALID_RECORD = "INVALID_RECORD"
    INVALID_TIMESTAMP = "INVALID_TIMESTAMP"
    MISSING_AVAILABILITY = "MISSING_AVAILABILITY"
    OUTSIDE_WINDOW = "OUTSIDE_WINDOW"
    FUTURE_OBSERVATION = "FUTURE_OBSERVATION"
    DUPLICATE_RECORD = "DUPLICATE_RECORD"
    CONFLICTING_RECORD = "CONFLICTING_RECORD"
    SUPERSEDED_REVISION = "SUPERSEDED_REVISION"
    INVALID_REVISION_ORDER = "INVALID_REVISION_ORDER"
    SOURCE_MISMATCH = "SOURCE_MISMATCH"
    UNSUPPORTED_DATA_MODE = "UNSUPPORTED_DATA_MODE"
    UNEXPECTED_INSTRUMENT = "UNEXPECTED_INSTRUMENT"
    TIMEFRAME_MISMATCH = "TIMEFRAME_MISMATCH"
    MISSING_INSTRUMENT = "MISSING_INSTRUMENT"
    MISSING_MARKET_BAR = "MISSING_MARKET_BAR"
    MISSING_INDICATOR = "MISSING_INDICATOR"
    MISSING_OPTIONAL_INDICATOR = "MISSING_OPTIONAL_INDICATOR"
    EMPTY_REQUIRED_DATASET = "EMPTY_REQUIRED_DATASET"
    PROVIDER_FAILURE = "PROVIDER_FAILURE"
    PORTFOLIO_POSITION_MISMATCH = "PORTFOLIO_POSITION_MISMATCH"
    PORTFOLIO_NAV_MISMATCH = "PORTFOLIO_NAV_MISMATCH"
    UNSUPPORTED_CURRENCY_COMBINATION = "UNSUPPORTED_CURRENCY_COMBINATION"


class QualityPolicy(Contract):
    """Requested indicators are required unless explicitly marked optional."""
    portfolio_tolerance: Financial = Field(default=Decimal("0.01"), ge=0)
    optional_indicators: tuple[Label, ...] = ()

    @field_validator("portfolio_tolerance", mode="before")
    @classmethod
    def require_exact_tolerance(cls, value: object) -> object:
        if isinstance(value, (float, bool)):
            raise ValueError("Use an exact Decimal, integer or decimal string")
        return value

    @field_validator("optional_indicators")
    @classmethod
    def canonical_indicators(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(sorted(set(values)))


class QualityIssue(Contract):
    """Category is supplied by the enclosing CategoryQualityReport."""
    code: IssueCode
    message: Label
    subject: Label | None = None

    @computed_field
    @property
    def severity(self) -> IssueSeverity:
        if self.code in {IssueCode.OUTSIDE_WINDOW, IssueCode.FUTURE_OBSERVATION,
                         IssueCode.SUPERSEDED_REVISION}:
            return IssueSeverity.INFO
        if self.code in {IssueCode.DUPLICATE_RECORD, IssueCode.MISSING_OPTIONAL_INDICATOR}:
            return IssueSeverity.WARNING
        return IssueSeverity.ERROR


Count = Annotated[int, Field(strict=True, ge=0)]


class QualityCounts(Contract):
    """Count each received record once. Missing coverage is an issue, not a row."""
    received: Count
    accepted: Count
    invalid: Count = 0
    duplicates: Count = 0
    conflicts: Count = 0
    future_excluded: Count = 0
    before_window_excluded: Count = 0
    superseded_revisions: Count = 0
    other_policy_exclusions: Count = 0

    @model_validator(mode="after")
    def reconcile(self) -> Self:
        classified = sum(value for name, value in self if name != "received")
        if self.received != classified:
            raise ValueError("Record classifications must sum to received")
        return self


class CategoryQualityReport(Contract):
    category: Category
    counts: QualityCounts
    issues: tuple[QualityIssue, ...] = ()

    @field_validator("issues")
    @classmethod
    def ordered_issues(cls, issues: tuple[QualityIssue, ...]) -> tuple[QualityIssue, ...]:
        return tuple(sorted(issues, key=lambda i: (i.code, i.subject or "", i.message)))

    @computed_field
    @property
    def status(self) -> QualityStatus:
        counts = self.counts
        # A successful news query can legitimately return no events.
        if self.category != Category.NEWS and not counts.accepted:
            return QualityStatus.FAIL
        if counts.invalid or counts.conflicts or counts.other_policy_exclusions:
            return QualityStatus.FAIL
        severities = {issue.severity for issue in self.issues}
        if IssueSeverity.ERROR in severities:
            return QualityStatus.FAIL
        if counts.duplicates or IssueSeverity.WARNING in severities:
            return QualityStatus.WARNING
        return QualityStatus.PASS


class DataQualityReport(Contract):
    window: DataWindow
    policy: QualityPolicy = QualityPolicy()
    categories: tuple[CategoryQualityReport, ...]

    @field_validator("categories")
    @classmethod
    def complete_categories(
        cls, reports: tuple[CategoryQualityReport, ...]
    ) -> tuple[CategoryQualityReport, ...]:
        indexed = {report.category: report for report in reports}
        if len(reports) != len(Category) or set(indexed) != set(Category):
            raise ValueError("Supply exactly one report for each provider category")
        return tuple(indexed[category] for category in Category)

    @model_validator(mode="after")
    def enforce_optional_policy(self) -> Self:
        for report in self.categories:
            for issue in report.issues:
                if issue.code == IssueCode.MISSING_OPTIONAL_INDICATOR and (
                    report.category != Category.MACRO
                    or issue.subject not in self.policy.optional_indicators
                ):
                    raise ValueError("Optional indicator must be declared in the macro policy")
        return self

    @computed_field
    @property
    def totals(self) -> QualityCounts:
        return QualityCounts(**{
            name: sum(getattr(report.counts, name) for report in self.categories)
            for name in QualityCounts.model_fields
        })

    @computed_field
    @property
    def status(self) -> QualityStatus:
        statuses = {report.status for report in self.categories}
        if QualityStatus.FAIL in statuses:
            return QualityStatus.FAIL
        if QualityStatus.WARNING in statuses:
            return QualityStatus.WARNING
        return QualityStatus.PASS

    @computed_field
    @property
    def research_ready(self) -> bool:
        return self.status in (QualityStatus.PASS, QualityStatus.WARNING)
