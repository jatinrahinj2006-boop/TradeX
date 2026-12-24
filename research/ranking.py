"""Deterministic candidate ranking with explicit criteria and tie-breaking.

Ranking uses only authoritative engine results attached to sweep candidates.
Missing or non-finite metric values always sort last, regardless of criterion
direction. After configured criteria and tie-breakers, a stable canonical
parameter/run-id fallback ensures reproducible ordering.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from functools import cmp_to_key
from typing import Any, Mapping, Sequence

from backtesting.models import freeze_value, serialize


_METRIC_NUMERIC_FIELDS = frozenset(
    {
        "total_return",
        "annualized_return",
        "annualized_volatility",
        "sharpe_ratio",
        "max_drawdown",
        "win_rate",
        "profit_factor",
        "trade_count",
        "total_fees",
        "total_slippage",
        "periods_per_year",
        "risk_free_rate_annual",
        "return_observations",
    }
)

_RESULT_NUMERIC_FIELDS = frozenset(
    {
        "initial_capital",
        "final_equity",
        "total_return",
        "total_fees",
        "total_slippage",
        "total_pnl",
        "realized_pnl_gross",
        "realized_pnl_net",
        "total_costs",
    }
)


@dataclass(frozen=True)
class RankingCriterion:
    """One explicit ranking criterion using a result/metric field."""

    metric: str
    direction: str = "max"

    def __post_init__(self) -> None:
        if not isinstance(self.metric, str) or not self.metric.strip():
            raise ValueError("metric must be a non-empty string")
        metric = self.metric.strip()
        if not isinstance(self.direction, str):
            raise ValueError("direction must be 'max' or 'min'")
        normalized = self.direction.strip().lower()
        if normalized in {"max", "desc", "descending", "higher"}:
            normalized = "max"
        elif normalized in {"min", "asc", "ascending", "lower"}:
            normalized = "min"
        else:
            raise ValueError("direction must be 'max' (higher is better) or 'min'")
        _resolve_metric_source(metric)
        object.__setattr__(self, "metric", metric)
        object.__setattr__(self, "direction", normalized)


def _resolve_metric_source(metric: str) -> tuple[str, str]:
    if not isinstance(metric, str) or not metric.strip():
        raise ValueError("metric must be a non-empty string")
    name = metric.strip()
    if name.startswith("metrics."):
        metric_name = name[len("metrics.") :]
        if metric_name not in _METRIC_NUMERIC_FIELDS:
            raise ValueError(f"unknown ranking metric {metric!r}")
        return "metrics", metric_name
    if name in _METRIC_NUMERIC_FIELDS:
        return "metrics", name
    if name in _RESULT_NUMERIC_FIELDS:
        return "result", name
    raise ValueError(f"unknown ranking metric {metric!r}")


DEFAULT_RANKING_CRITERIA: tuple[RankingCriterion, ...] = (
    RankingCriterion("sharpe_ratio", "max"),
)
DEFAULT_TIE_BREAKERS: tuple[RankingCriterion, ...] = ()


def normalize_ranking_config(
    criteria: Sequence[RankingCriterion] | RankingCriterion | None = None,
    tie_breakers: Sequence[RankingCriterion] | RankingCriterion = (),
) -> tuple[tuple[RankingCriterion, ...], tuple[RankingCriterion, ...]]:
    """Validate and normalize criteria/tie-breakers to immutable tuples."""

    if criteria is None:
        criteria_tuple = DEFAULT_RANKING_CRITERIA
    elif isinstance(criteria, RankingCriterion):
        criteria_tuple = (criteria,)
    else:
        criteria_tuple = tuple(criteria)
    if not criteria_tuple:
        raise ValueError("at least one ranking criterion is required")
    for criterion in criteria_tuple:
        if not isinstance(criterion, RankingCriterion):
            raise ValueError("criteria must contain RankingCriterion values")

    if isinstance(tie_breakers, RankingCriterion):
        tie_tuple = (tie_breakers,)
    else:
        tie_tuple = tuple(tie_breakers)
    for criterion in tie_tuple:
        if not isinstance(criterion, RankingCriterion):
            raise ValueError("tie_breakers must contain RankingCriterion values")
    return criteria_tuple, tie_tuple


def resolve_candidate_metric(candidate: Any, metric: str) -> float | None:
    """Resolve a finite numeric metric from a candidate's authoritative result."""

    if isinstance(candidate, RankingCriterion):
        raise TypeError("candidate expected, not RankingCriterion")
    source, name = _resolve_metric_source(metric)
    result = getattr(candidate, "result", candidate)
    if source == "metrics":
        metrics = getattr(result, "metrics", None)
        if metrics is None:
            raise ValueError("candidate result has no metrics object")
        value = getattr(metrics, name, None)
    else:
        value = getattr(result, name, None)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"metric {metric!r} is not numeric: {value!r}")
    number = float(value)
    if not math.isfinite(number):
        return None
    return number


@dataclass(frozen=True)
class RankedCandidate:
    """A candidate with deterministic rank and resolved criterion values."""

    rank: int
    candidate: Any
    criteria_values: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.rank, int) or isinstance(self.rank, bool) or self.rank < 1:
            raise ValueError("rank must be a positive integer")
        object.__setattr__(
            self, "criteria_values", freeze_value(self.criteria_values)
        )

    @property
    def result(self):
        return self.candidate.result

    @property
    def parameter_provenance(self) -> Mapping[str, Any]:
        return self.candidate.parameter_provenance

    @property
    def run_id(self) -> str:
        return self.candidate.result.run_id

    def to_dict(self) -> dict[str, Any]:
        return serialize(self)


def _fallback_key(candidate: Any) -> tuple[str, str]:
    result = getattr(candidate, "result", None)
    run_id = getattr(result, "run_id", None)
    if run_id is None:
        run_id = getattr(candidate, "run_id", "")
    provenance = getattr(candidate, "parameter_provenance", {}) or {}
    canonical = json.dumps(
        serialize(provenance),
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return (canonical, str(run_id))


def _compare_candidates(
    left: Any,
    right: Any,
    criteria: tuple[RankingCriterion, ...],
    tie_breakers: tuple[RankingCriterion, ...],
) -> int:
    for criterion in criteria + tie_breakers:
        left_value = resolve_candidate_metric(left, criterion.metric)
        right_value = resolve_candidate_metric(right, criterion.metric)
        if left_value is None and right_value is None:
            continue
        if left_value is None:
            return 1
        if right_value is None:
            return -1
        if left_value == right_value:
            continue
        if criterion.direction == "max":
            return -1 if left_value > right_value else 1
        return -1 if left_value < right_value else 1
    left_key = _fallback_key(left)
    right_key = _fallback_key(right)
    if left_key < right_key:
        return -1
    if left_key > right_key:
        return 1
    return 0


def rank_candidates(
    candidates: Sequence[Any],
    criteria: Sequence[RankingCriterion] | RankingCriterion | None = None,
    tie_breakers: Sequence[RankingCriterion] | RankingCriterion = (),
) -> tuple[RankedCandidate, ...]:
    """Return candidates sorted by explicit criteria and tie-breakers.

    Callers should supply criteria and tie-breakers explicitly when the default
    Sharpe-max ordering is not appropriate. Missing/None metrics sort last.
    """

    criteria_tuple, tie_tuple = normalize_ranking_config(criteria, tie_breakers)
    candidate_list = list(candidates)
    ordered = sorted(
        candidate_list,
        key=cmp_to_key(
            lambda left, right: _compare_candidates(
                left, right, criteria_tuple, tie_tuple
            )
        ),
    )
    ranked: list[RankedCandidate] = []
    all_criteria = criteria_tuple + tie_tuple
    for position, candidate in enumerate(ordered, start=1):
        values = {
            criterion.metric: resolve_candidate_metric(candidate, criterion.metric)
            for criterion in all_criteria
        }
        ranked.append(
            RankedCandidate(
                rank=position,
                candidate=candidate,
                criteria_values=values,
            )
        )
    return tuple(ranked)


__all__ = [
    "DEFAULT_RANKING_CRITERIA",
    "DEFAULT_TIE_BREAKERS",
    "RankedCandidate",
    "RankingCriterion",
    "normalize_ranking_config",
    "rank_candidates",
    "resolve_candidate_metric",
]
