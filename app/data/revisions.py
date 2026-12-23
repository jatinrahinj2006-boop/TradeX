"""Select one historically eligible release per consistent macro family."""
from collections import defaultdict
from collections.abc import Iterable
from itertools import pairwise

from app.data.duplicates import (
    Exclusion, ResolutionResult, _macro_family, _result, resolve_macro_duplicates,
)
from app.data.normalization import RawRecord
from app.schemas.ingestion import DataWindow
from app.schemas.macro import MacroObservation
from app.schemas.quality import IssueCode


def select_macro_revisions(
    records: Iterable[MacroObservation | RawRecord], window: DataWindow | RawRecord
) -> ResolutionResult[MacroObservation]:
    """Keep the greatest eligible revision only if the entire family is consistent.

    Revision gaps and tied timestamps are allowed. No later release or record
    outside the window participates in comparison, reporting or fallback.
    """
    batch = resolve_macro_duplicates(records, window)
    blocked = {
        _macro_family(item.record) for item in batch.exclusions
        if item.code == IssueCode.CONFLICTING_RECORD
    }
    families = defaultdict(list)
    for row in batch.records:
        families[_macro_family(row)].append(row)

    removed = list(batch.exclusions)
    selected = set()
    for family, rows in families.items():
        rows.sort(key=lambda row: row.revision_number)
        if family in blocked:
            removed.extend(Exclusion(row, "other_policy_exclusions", IssueCode.CONFLICTING_RECORD,
                                     "Release withheld because another revision conflicts.")
                           for row in rows)
        elif len({row.unit for row in rows}) != 1:
            removed.extend(Exclusion(row, "conflicts", IssueCode.CONFLICTING_RECORD,
                                     "Revisions use inconsistent economic units.")
                           for row in rows)
        elif any(a.released_at > b.released_at or a.available_at > b.available_at
                 for a, b in pairwise(rows)):
            removed.extend(Exclusion(row, "invalid", IssueCode.INVALID_REVISION_ORDER,
                                     "Release or availability order contradicts revision order.")
                           for row in rows)
        else:
            selected.add(rows[-1])
            removed.extend(Exclusion(row, "superseded_revisions", IssueCode.SUPERSEDED_REVISION,
                                     "A later eligible revision was selected.")
                           for row in rows[:-1])

    # Preserve the availability stage's deterministic chronological order.
    return _result(batch.availability_report, (r for r in batch.records if r in selected), removed)
