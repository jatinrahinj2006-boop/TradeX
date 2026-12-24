"""Reconcile each historical snapshot independently, without conversions or repairs."""
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Context, Decimal, DecimalException, Inexact, localcontext
from uuid import UUID

from app.data import duplicates
from app.data.coverage import (
    CategoryValidationResult, _exclude, _finish, _LABEL, _mismatch, _source,
)
from app.data.normalization import RawRecord
from app.schemas.ingestion import DataWindow
from app.schemas.portfolio import PortfolioSnapshot
from app.schemas.quality import IssueCode, QualityIssue, QualityPolicy


@dataclass(frozen=True, slots=True)
class SnapshotCheck:
    snapshot: PortfolioSnapshot
    calculated_values: tuple[Decimal, ...]
    nav_from_reported: Decimal | None
    nav_from_calculated: Decimal | None
    issues: tuple[QualityIssue, ...]


def _context(snapshot: PortfolioSnapshot) -> Context:
    # Allow both operand widths for multiplication, aligned sums, and carries.
    # Bound work for hostile compact inputs such as 1E+999999999.
    width = 1
    for value in (snapshot.cash_balance, snapshot.net_asset_value,
                  *(v for p in snapshot.positions for v in (p.quantity, p.market_price, p.market_value))):
        width = max(width, abs(value.adjusted()), abs(value.as_tuple().exponent))
    if width > 100_000:
        raise ValueError("Unsupported reconciliation precision")
    context = Context(prec=4 * (width + 1) + len(str(len(snapshot.positions) + 2)))
    context.traps[Inexact] = True
    return context


def _check_snapshot(snapshot: PortfolioSnapshot, policy: QualityPolicy) -> SnapshotCheck:
    issues = []
    compatible = all(p.currency == snapshot.base_currency for p in snapshot.positions)
    if not compatible:
        issues.append(QualityIssue(
            code=IssueCode.UNSUPPORTED_CURRENCY_COMBINATION, subject=snapshot.portfolio_reference,
            message="Cannot aggregate positions outside the portfolio base currency.",
        ))
    try:
        with localcontext(_context(snapshot)):
            values = tuple(p.quantity * p.market_price for p in snapshot.positions)
            for index, (position, value) in enumerate(zip(snapshot.positions, values)):
                if abs(value - position.market_value) > policy.portfolio_tolerance:
                    issues.append(QualityIssue(
                        code=IssueCode.PORTFOLIO_POSITION_MISMATCH, subject=position.instrument,
                        message=f"Position {index + 1} market value differs from quantity times price.",
                    ))
            reported = calculated = None
            if compatible:
                reported = sum((p.market_value for p in snapshot.positions), snapshot.cash_balance)
                calculated = sum(values, snapshot.cash_balance)
                if abs(reported - snapshot.net_asset_value) > policy.portfolio_tolerance:
                    issues.append(QualityIssue(
                        code=IssueCode.PORTFOLIO_NAV_MISMATCH, subject=snapshot.portfolio_reference,
                        message="NAV differs from cash plus reported position values.",
                    ))
    except (DecimalException, ValueError, OverflowError):
        issues.append(QualityIssue(code=IssueCode.INVALID_RECORD, subject=snapshot.portfolio_reference,
                                   message="Cannot reconcile snapshot exactly."))
        return SnapshotCheck(snapshot, (), None, None, tuple(issues))
    return SnapshotCheck(snapshot, values, reported, calculated, tuple(issues))


def validate_portfolio_snapshots(
    records: Iterable[PortfolioSnapshot | RawRecord], window: DataWindow | RawRecord, *,
    portfolio_reference: str, policy: QualityPolicy = QualityPolicy(), source_id: UUID | str | None = None,
) -> CategoryValidationResult[PortfolioSnapshot, tuple[SnapshotCheck, ...]]:
    policy = QualityPolicy.model_validate(dict(policy) if isinstance(policy, QualityPolicy) else policy)
    reference = _LABEL.validate_python(portfolio_reference)
    batch = duplicates.resolve_portfolio_snapshots(records, window)
    source = _source(batch.records, source_id)
    checks, excluded, issues = [], [], []
    for row in batch.records:
        issue = _mismatch(row, source)
        if not issue and row.portfolio_reference != reference:
            issue = QualityIssue(code=IssueCode.INVALID_RECORD, subject=row.portfolio_reference,
                                 message="Unexpected portfolio reference.")
        if issue:
            issues.append(issue)
            excluded.append(_exclude(row, issue))
            continue
        check = _check_snapshot(row, policy)
        checks.append(check)
        issues.extend(check.issues)
        if check.issues:
            # Currency incompatibility takes precedence over arithmetic errors.
            first = check.issues[0]
            counter = ("other_policy_exclusions"
                       if first.code == IssueCode.UNSUPPORTED_CURRENCY_COMBINATION else "invalid")
            excluded.append(_exclude(row, first, counter))
    return _finish(batch, tuple(checks), excluded, issues)


def validate_portfolio_snapshot(
    snapshot: PortfolioSnapshot | RawRecord, window: DataWindow | RawRecord, *,
    portfolio_reference: str, policy: QualityPolicy = QualityPolicy(), source_id: UUID | str | None = None,
) -> CategoryValidationResult[PortfolioSnapshot, tuple[SnapshotCheck, ...]]:
    """Single raw observation, with the same historical gate and report as a batch."""
    return validate_portfolio_snapshots(
        (snapshot,), window, portfolio_reference=portfolio_reference, policy=policy, source_id=source_id,
    )
