"""Deterministic parameter sweeps and sensitivity analysis.

The research layer generates scheduling inputs and orchestrates runs, but every
candidate is evaluated by a fresh event-driven ``BacktestEngine`` run. All
orders, executions, portfolio accounting, costs, equity curves, metrics, and
trade records therefore come exclusively from the authoritative engine.

Datasets are validated once and reused across candidates. Each candidate gets a
fresh strategy instance (enforced by the runner), a fresh engine, and fresh
portfolio/OMS/execution state. No mutable engine state is shared between
candidates.
"""

from __future__ import annotations

import copy
import itertools
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

import pandas as pd

from backtesting.config import BacktestConfig
from backtesting.data.snapshot import DataSnapshot
from backtesting.data.validator import ValidatedMarketData, validate_market_data
from backtesting.engine import BacktestEngine
from backtesting.models import freeze_value, serialize
from backtesting.result import BacktestResult
from backtesting.strategy import (
    ScheduledSignalStrategy,
    SignalSeries,
    Strategy,
)

from .ranking import (
    RankedCandidate,
    RankingCriterion,
    normalize_ranking_config,
    rank_candidates,
    resolve_candidate_metric,
)
from .signals import SmaCrossoverParams, generate_sma_crossover_signals


def _resolve_validated(
    data: ValidatedMarketData | pd.DataFrame,
    *,
    symbol: str | None,
    config: BacktestConfig,
) -> ValidatedMarketData:
    if not isinstance(config, BacktestConfig):
        raise TypeError("config must be a BacktestConfig")
    if isinstance(data, ValidatedMarketData):
        if symbol is not None:
            if not isinstance(symbol, str) or not symbol.strip():
                raise ValueError("symbol must be a non-empty string when supplied")
            if symbol.strip() != data.symbol:
                raise ValueError(
                    f"requested symbol {symbol.strip()!r} does not match validated "
                    f"dataset symbol {data.symbol!r}"
                )
        return data
    if isinstance(data, pd.DataFrame):
        if not isinstance(symbol, str) or not symbol.strip():
            raise ValueError("symbol is required when validating a DataFrame")
        return validate_market_data(
            data,
            symbol.strip(),
            gap_policy=config.gap_policy,
            gap_factor=config.gap_factor,
            calendar=config.market_calendar,
            timestamp_unit=config.timestamp_unit,
        )
    raise TypeError("data must be a ValidatedMarketData or pandas DataFrame")


def _require_non_empty_sequence(name: str, values: Any) -> tuple[Any, ...]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise ValueError(f"{name} must be a non-empty sequence")
    values_tuple = tuple(values)
    if not values_tuple:
        raise ValueError(f"{name} must be a non-empty sequence")
    return values_tuple


def expand_parameter_grid(
    parameter_grid: Mapping[str, Sequence[Any]] | Sequence[Mapping[str, Any]],
) -> tuple[Mapping[str, Any], ...]:
    """Expand a parameter grid deterministically.

    Mapping grids are expanded as a Cartesian product with keys sorted
    alphabetically and each value sequence kept in caller order. Sequence-of-
    mappings grids preserve caller order exactly.
    """

    if isinstance(parameter_grid, Mapping):
        if not parameter_grid:
            raise ValueError("parameter_grid must not be empty")
        for key in parameter_grid:
            if not isinstance(key, str) or not key.strip():
                raise ValueError("parameter_grid keys must be non-empty strings")
        keys = sorted(parameter_grid)
        value_sequences = []
        for key in keys:
            values = parameter_grid[key]
            if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
                raise ValueError(
                    f"parameter_grid[{key!r}] must be a non-empty sequence"
                )
            values_tuple = tuple(values)
            if not values_tuple:
                raise ValueError(
                    f"parameter_grid[{key!r}] must be a non-empty sequence"
                )
            value_sequences.append(values_tuple)
        return tuple(
            dict(zip(keys, combination))
            for combination in itertools.product(*value_sequences)
        )
    if isinstance(parameter_grid, Sequence) and not isinstance(
        parameter_grid, (str, bytes)
    ):
        if not parameter_grid:
            raise ValueError("parameter_grid must not be empty")
        combinations: list[Mapping[str, Any]] = []
        for index, combination in enumerate(parameter_grid):
            if not isinstance(combination, Mapping):
                raise ValueError(
                    f"parameter_grid[{index}] must be a mapping of parameters"
                )
            copied: dict[str, Any] = {}
            for key, value in combination.items():
                if not isinstance(key, str) or not key.strip():
                    raise ValueError(
                        f"parameter_grid[{index}] keys must be non-empty strings"
                    )
                copied[key] = value
            combinations.append(copied)
        return tuple(combinations)
    raise TypeError(
        "parameter_grid must be a mapping of sequences or a sequence of mappings"
    )


@dataclass(frozen=True)
class SweepCandidate:
    """One sweep candidate with its authoritative engine result and provenance."""

    candidate_index: int
    parameters: Mapping[str, Any]
    parameter_provenance: Mapping[str, Any]
    strategy_id: str
    result: BacktestResult
    signal_series: SignalSeries | None = None

    def __post_init__(self) -> None:
        if (
            not isinstance(self.candidate_index, int)
            or isinstance(self.candidate_index, bool)
            or self.candidate_index < 0
        ):
            raise ValueError("candidate_index must be a non-negative integer")
        if not isinstance(self.parameters, Mapping):
            raise TypeError("parameters must be a mapping")
        if not isinstance(self.parameter_provenance, Mapping):
            raise TypeError("parameter_provenance must be a mapping")
        if not isinstance(self.strategy_id, str) or not self.strategy_id.strip():
            raise ValueError("strategy_id must be a non-empty string")
        if not isinstance(self.result, BacktestResult):
            raise TypeError("result must be a BacktestResult")
        if self.signal_series is not None and not isinstance(
            self.signal_series, SignalSeries
        ):
            raise TypeError("signal_series must be a SignalSeries or None")
        object.__setattr__(self, "parameters", freeze_value(dict(self.parameters)))
        object.__setattr__(
            self,
            "parameter_provenance",
            freeze_value(dict(self.parameter_provenance)),
        )

    @property
    def run_id(self) -> str:
        return self.result.run_id

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "candidate_index": self.candidate_index,
            "run_id": self.result.run_id,
            "strategy_id": self.strategy_id,
            "parameters": serialize(self.parameters),
            "parameter_provenance": serialize(self.parameter_provenance),
            "result": self.result.to_dict(),
        }
        if self.signal_series is not None:
            payload["signal_series"] = self.signal_series.to_dict()
        return payload


@dataclass(frozen=True)
class SweepResult:
    """All sweep candidates, authoritative results, and deterministic ranking."""

    data_snapshot: DataSnapshot
    candidates: tuple[SweepCandidate, ...]
    ranked: tuple[RankedCandidate, ...]
    criteria: tuple[RankingCriterion, ...]
    tie_breakers: tuple[RankingCriterion, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "candidates", tuple(self.candidates))
        object.__setattr__(self, "ranked", tuple(self.ranked))
        object.__setattr__(self, "criteria", tuple(self.criteria))
        object.__setattr__(self, "tie_breakers", tuple(self.tie_breakers))
        if len(self.ranked) != len(self.candidates):
            raise ValueError("ranked must contain exactly one entry per candidate")

    @property
    def best(self) -> SweepCandidate | None:
        return self.ranked[0].candidate if self.ranked else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "data_snapshot": self.data_snapshot.to_dict(),
            "criteria": [
                {"metric": criterion.metric, "direction": criterion.direction}
                for criterion in self.criteria
            ],
            "tie_breakers": [
                {"metric": criterion.metric, "direction": criterion.direction}
                for criterion in self.tie_breakers
            ],
            "candidates": [candidate.to_dict() for candidate in self.candidates],
            "ranking": [
                {
                    "rank": ranked.rank,
                    "candidate_index": ranked.candidate.candidate_index,
                    "run_id": ranked.result.run_id,
                    "criteria_values": serialize(ranked.criteria_values),
                }
                for ranked in self.ranked
            ],
        }


def _candidate_provenance(
    *,
    parameters: Mapping[str, Any],
    result: BacktestResult,
    signal_series: SignalSeries | None,
) -> Mapping[str, Any]:
    assumptions = result.assumptions
    payload: dict[str, Any] = {
        "parameters": dict(parameters),
        "strategy_id": result.strategy_id,
        "strategy_version": assumptions.get("strategy_version"),
        "strategy_class": assumptions.get("strategy_class"),
        "strategy_config": assumptions.get("strategy_config"),
        "engine_version": assumptions.get("engine_version"),
        "validator_version": assumptions.get("validator_version"),
        "data_sha256": result.data_snapshot.sha256,
        "run_id": result.run_id,
    }
    if signal_series is not None:
        payload["signal_provenance"] = signal_series.parameter_provenance
        payload["signal_strategy_id"] = signal_series.strategy_id
    return freeze_value(payload)


def _copy_parameters(parameters: Mapping[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(dict(parameters))


def _ensure_fresh_strategy(
    strategy: Any,
    *,
    seen_ids: set[int],
    seen_references: list[Any],
) -> Strategy:
    if not isinstance(strategy, Strategy):
        raise TypeError("strategy_factory must return an object implementing Strategy")
    identifier = id(strategy)
    if identifier in seen_ids:
        raise ValueError(
            "strategy_factory must return a fresh strategy instance for every candidate"
        )
    seen_ids.add(identifier)
    # Keep references alive so Python cannot reuse an id during this sweep.
    seen_references.append(strategy)
    return strategy


def run_parameter_sweep(
    data: ValidatedMarketData | pd.DataFrame,
    strategy_factory: Callable[[Mapping[str, Any]], Strategy],
    parameter_grid: Mapping[str, Sequence[Any]] | Sequence[Mapping[str, Any]],
    config: BacktestConfig,
    *,
    symbol: str | None = None,
    criteria: Sequence[RankingCriterion] | RankingCriterion | None = None,
    tie_breakers: Sequence[RankingCriterion] | RankingCriterion = (),
) -> SweepResult:
    """Run a deterministic sweep with fresh strategies and isolated engine state."""

    if not callable(strategy_factory):
        raise TypeError("strategy_factory must be callable")
    validated = _resolve_validated(data, symbol=symbol, config=config)
    combinations = expand_parameter_grid(parameter_grid)
    criteria_tuple, tie_tuple = normalize_ranking_config(criteria, tie_breakers)

    seen_ids: set[int] = set()
    seen_references: list[Any] = []
    candidates: list[SweepCandidate] = []
    for candidate_index, raw_parameters in enumerate(combinations):
        # Freeze a private provenance copy before handing a deep copy to the
        # factory so strategy or mutable-parameter mutation cannot leak.
        provenance_parameters = freeze_value(copy.deepcopy(dict(raw_parameters)))
        factory_parameters = _copy_parameters(raw_parameters)
        strategy = _ensure_fresh_strategy(
            strategy_factory(factory_parameters),
            seen_ids=seen_ids,
            seen_references=seen_references,
        )
        result = BacktestEngine().run_validated(validated, strategy, config)
        candidates.append(
            SweepCandidate(
                candidate_index=candidate_index,
                parameters=provenance_parameters,
                parameter_provenance=_candidate_provenance(
                    parameters=provenance_parameters,
                    result=result,
                    signal_series=None,
                ),
                strategy_id=result.strategy_id,
                result=result,
            )
        )

    ranked = rank_candidates(candidates, criteria_tuple, tie_tuple)
    return SweepResult(
        data_snapshot=validated.snapshot,
        candidates=tuple(candidates),
        ranked=ranked,
        criteria=criteria_tuple,
        tie_breakers=tie_tuple,
    )


def _run_sma_candidate(
    validated: ValidatedMarketData,
    config: BacktestConfig,
    params: SmaCrossoverParams,
    *,
    candidate_index: int,
    strategy_id: str,
) -> SweepCandidate:
    series = generate_sma_crossover_signals(
        validated,
        params,
        strategy_id=strategy_id,
    )
    strategy = ScheduledSignalStrategy(series, validate_against=validated)
    result = BacktestEngine().run_validated(validated, strategy, config)
    parameters = freeze_value(params.to_provenance())
    return SweepCandidate(
        candidate_index=candidate_index,
        parameters=parameters,
        parameter_provenance=_candidate_provenance(
            parameters=parameters,
            result=result,
            signal_series=series,
        ),
        strategy_id=result.strategy_id,
        result=result,
        signal_series=series,
    )


def run_sma_crossover_sweep(
    data: ValidatedMarketData | pd.DataFrame,
    *,
    config: BacktestConfig,
    fast_windows: Sequence[int],
    slow_windows: Sequence[int],
    trade_sizes: Sequence[float] = (100.0,),
    symbol: str | None = None,
    strategy_id: str = "sma_crossover",
    criteria: Sequence[RankingCriterion] | RankingCriterion | None = None,
    tie_breakers: Sequence[RankingCriterion] | RankingCriterion = (),
) -> SweepResult:
    """Sweep vectorized SMA-crossover parameters through scheduled replay.

    Invalid combinations with ``fast_window >= slow_window`` are skipped. All
    valid combinations are evaluated by fresh ``ScheduledSignalStrategy`` and
    engine state and ranked by the configured authoritative-result criteria.
    """

    if not isinstance(strategy_id, str) or not strategy_id.strip():
        raise ValueError("strategy_id must be a non-empty string")
    validated = _resolve_validated(data, symbol=symbol, config=config)
    fast_values = _require_non_empty_sequence("fast_windows", fast_windows)
    slow_values = _require_non_empty_sequence("slow_windows", slow_windows)
    size_values = _require_non_empty_sequence("trade_sizes", trade_sizes)
    criteria_tuple, tie_tuple = normalize_ranking_config(criteria, tie_breakers)

    candidates: list[SweepCandidate] = []
    for fast_window in fast_values:
        for slow_window in slow_values:
            if (
                isinstance(fast_window, int)
                and not isinstance(fast_window, bool)
                and isinstance(slow_window, int)
                and not isinstance(slow_window, bool)
                and fast_window >= slow_window
            ):
                continue
            for trade_size in size_values:
                params = SmaCrossoverParams(
                    fast_window=fast_window,
                    slow_window=slow_window,
                    trade_size=trade_size,
                )
                candidates.append(
                    _run_sma_candidate(
                        validated,
                        config,
                        params,
                        candidate_index=len(candidates),
                        strategy_id=strategy_id,
                    )
                )

    if not candidates:
        raise ValueError("no valid SMA crossover parameter combinations were supplied")

    ranked = rank_candidates(candidates, criteria_tuple, tie_tuple)
    return SweepResult(
        data_snapshot=validated.snapshot,
        candidates=tuple(candidates),
        ranked=ranked,
        criteria=criteria_tuple,
        tie_breakers=tie_tuple,
    )


@dataclass(frozen=True)
class SensitivityPoint:
    """One one-at-a-time variation relative to a baseline candidate."""

    parameter: str
    parameter_value: Any
    candidate: SweepCandidate
    metric: str
    metric_value: float | None
    baseline_metric_value: float | None
    absolute_delta: float | None
    relative_delta: float | None

    def __post_init__(self) -> None:
        if not isinstance(self.parameter, str) or not self.parameter.strip():
            raise ValueError("parameter must be a non-empty string")
        if not isinstance(self.metric, str) or not self.metric.strip():
            raise ValueError("metric must be a non-empty string")
        if not isinstance(self.candidate, SweepCandidate):
            raise TypeError("candidate must be a SweepCandidate")
        object.__setattr__(self, "parameter_value", freeze_value(self.parameter_value))

    def to_dict(self) -> dict[str, Any]:
        return {
            "parameter": self.parameter,
            "parameter_value": serialize(self.parameter_value),
            "metric": self.metric,
            "metric_value": self.metric_value,
            "baseline_metric_value": self.baseline_metric_value,
            "absolute_delta": self.absolute_delta,
            "relative_delta": self.relative_delta,
            "run_id": self.candidate.result.run_id,
            "candidate_index": self.candidate.candidate_index,
        }


@dataclass(frozen=True)
class SensitivityResult:
    """Baseline plus one-at-a-time sensitivity measurements."""

    data_snapshot: DataSnapshot
    metric: str
    baseline: SweepCandidate
    points: tuple[SensitivityPoint, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        object.__setattr__(self, "points", tuple(self.points))

    @property
    def baseline_metric_value(self) -> float | None:
        return resolve_candidate_metric(self.baseline, self.metric)

    def to_dict(self) -> dict[str, Any]:
        return {
            "data_snapshot": self.data_snapshot.to_dict(),
            "metric": self.metric,
            "baseline_metric_value": self.baseline_metric_value,
            "baseline": self.baseline.to_dict(),
            "points": [point.to_dict() for point in self.points],
        }


def _make_sensitivity_point(
    *,
    parameter: str,
    parameter_value: Any,
    candidate: SweepCandidate,
    baseline_metric_value: float | None,
    metric: str,
) -> SensitivityPoint:
    metric_value = resolve_candidate_metric(candidate, metric)
    absolute_delta: float | None = None
    relative_delta: float | None = None
    if metric_value is not None and baseline_metric_value is not None:
        absolute_delta = metric_value - baseline_metric_value
        if baseline_metric_value != 0.0:
            relative_delta = absolute_delta / abs(baseline_metric_value)
    return SensitivityPoint(
        parameter=parameter,
        parameter_value=parameter_value,
        candidate=candidate,
        metric=metric,
        metric_value=metric_value,
        baseline_metric_value=baseline_metric_value,
        absolute_delta=absolute_delta,
        relative_delta=relative_delta,
    )


def _resolve_sensitivity_metric(metric: str) -> str:
    # Reuse ranking criterion validation to ensure the metric is known.
    criterion = RankingCriterion(metric, "max")
    return criterion.metric


def run_sensitivity_analysis(
    data: ValidatedMarketData | pd.DataFrame,
    strategy_factory: Callable[[Mapping[str, Any]], Strategy],
    baseline_parameters: Mapping[str, Any],
    variations: Mapping[str, Sequence[Any]],
    config: BacktestConfig,
    *,
    symbol: str | None = None,
    metric: str = "sharpe_ratio",
) -> SensitivityResult:
    """Vary one parameter at a time around a baseline using authoritative runs."""

    if not callable(strategy_factory):
        raise TypeError("strategy_factory must be callable")
    if not isinstance(baseline_parameters, Mapping):
        raise TypeError("baseline_parameters must be a mapping")
    if not isinstance(variations, Mapping):
        raise TypeError("variations must be a mapping")
    validated = _resolve_validated(data, symbol=symbol, config=config)
    resolved_metric = _resolve_sensitivity_metric(metric)

    baseline_params = _copy_parameters(baseline_parameters)
    for key in baseline_params:
        if not isinstance(key, str) or not key.strip():
            raise ValueError("baseline_parameters keys must be non-empty strings")
    variation_keys = sorted(variations)
    normalized_variations: dict[str, tuple[Any, ...]] = {}
    for key in variation_keys:
        if not isinstance(key, str) or not key.strip():
            raise ValueError("variations keys must be non-empty strings")
        if key not in baseline_params:
            raise ValueError(
                f"variation parameter {key!r} is not present in baseline_parameters"
            )
        values = _require_non_empty_sequence(f"variations[{key!r}]", variations[key])
        normalized_variations[key] = values

    seen_ids: set[int] = set()
    seen_references: list[Any] = []
    baseline_strategy = _ensure_fresh_strategy(
        strategy_factory(_copy_parameters(baseline_params)),
        seen_ids=seen_ids,
        seen_references=seen_references,
    )
    baseline_result = BacktestEngine().run_validated(
        validated, baseline_strategy, config
    )
    baseline_provenance_parameters = freeze_value(copy.deepcopy(baseline_params))
    baseline = SweepCandidate(
        candidate_index=0,
        parameters=baseline_provenance_parameters,
        parameter_provenance=_candidate_provenance(
            parameters=baseline_provenance_parameters,
            result=baseline_result,
            signal_series=None,
        ),
        strategy_id=baseline_result.strategy_id,
        result=baseline_result,
    )
    baseline_metric_value = resolve_candidate_metric(baseline, resolved_metric)

    points: list[SensitivityPoint] = []
    next_candidate_index = 1
    for parameter_key in variation_keys:
        baseline_value = baseline_params[parameter_key]
        for variation_value in normalized_variations[parameter_key]:
            if variation_value == baseline_value:
                candidate = baseline
            else:
                varied = _copy_parameters(baseline_params)
                varied[parameter_key] = copy.deepcopy(variation_value)
                strategy = _ensure_fresh_strategy(
                    strategy_factory(_copy_parameters(varied)),
                    seen_ids=seen_ids,
                    seen_references=seen_references,
                )
                result = BacktestEngine().run_validated(validated, strategy, config)
                provenance_parameters = freeze_value(copy.deepcopy(varied))
                candidate = SweepCandidate(
                    candidate_index=next_candidate_index,
                    parameters=provenance_parameters,
                    parameter_provenance=_candidate_provenance(
                        parameters=provenance_parameters,
                        result=result,
                        signal_series=None,
                    ),
                    strategy_id=result.strategy_id,
                    result=result,
                )
                next_candidate_index += 1
            points.append(
                _make_sensitivity_point(
                    parameter=parameter_key,
                    parameter_value=variation_value,
                    candidate=candidate,
                    baseline_metric_value=baseline_metric_value,
                    metric=resolved_metric,
                )
            )

    return SensitivityResult(
        data_snapshot=validated.snapshot,
        metric=resolved_metric,
        baseline=baseline,
        points=tuple(points),
    )


def run_sma_crossover_sensitivity(
    data: ValidatedMarketData | pd.DataFrame,
    *,
    config: BacktestConfig,
    baseline: SmaCrossoverParams,
    variations: Mapping[str, Sequence[Any]],
    symbol: str | None = None,
    strategy_id: str = "sma_crossover",
    metric: str = "sharpe_ratio",
) -> SensitivityResult:
    """One-at-a-time SMA parameter sensitivity with scheduled replay."""

    if not isinstance(baseline, SmaCrossoverParams):
        raise TypeError("baseline must be a SmaCrossoverParams instance")
    if not isinstance(variations, Mapping):
        raise TypeError("variations must be a mapping")
    if not isinstance(strategy_id, str) or not strategy_id.strip():
        raise ValueError("strategy_id must be a non-empty string")
    validated = _resolve_validated(data, symbol=symbol, config=config)
    resolved_metric = _resolve_sensitivity_metric(metric)
    baseline_parameters = baseline.to_provenance()
    variation_keys = sorted(variations)
    normalized: dict[str, tuple[Any, ...]] = {}
    for key in variation_keys:
        if key not in baseline_parameters:
            raise ValueError(
                f"variation parameter {key!r} is not a supported SMA parameter"
            )
        normalized[key] = _require_non_empty_sequence(
            f"variations[{key!r}]", variations[key]
        )

    baseline_candidate = _run_sma_candidate(
        validated,
        config,
        baseline,
        candidate_index=0,
        strategy_id=strategy_id,
    )
    baseline_metric_value = resolve_candidate_metric(
        baseline_candidate, resolved_metric
    )
    points: list[SensitivityPoint] = []
    next_candidate_index = 1
    for parameter_key in variation_keys:
        baseline_value = baseline_parameters[parameter_key]
        for variation_value in normalized[parameter_key]:
            if variation_value == baseline_value:
                candidate = baseline_candidate
            else:
                varied_parameters = dict(baseline_parameters)
                varied_parameters[parameter_key] = variation_value
                fast_value = varied_parameters["fast_window"]
                slow_value = varied_parameters["slow_window"]
                if (
                    isinstance(fast_value, int)
                    and not isinstance(fast_value, bool)
                    and isinstance(slow_value, int)
                    and not isinstance(slow_value, bool)
                    and fast_value >= slow_value
                ):
                    # Match sweep behaviour: skip invalid window orderings.
                    continue
                params = SmaCrossoverParams(**varied_parameters)
                candidate = _run_sma_candidate(
                    validated,
                    config,
                    params,
                    candidate_index=next_candidate_index,
                    strategy_id=strategy_id,
                )
                next_candidate_index += 1
            points.append(
                _make_sensitivity_point(
                    parameter=parameter_key,
                    parameter_value=variation_value,
                    candidate=candidate,
                    baseline_metric_value=baseline_metric_value,
                    metric=resolved_metric,
                )
            )

    return SensitivityResult(
        data_snapshot=validated.snapshot,
        metric=resolved_metric,
        baseline=baseline_candidate,
        points=tuple(points),
    )


__all__ = [
    "SensitivityPoint",
    "SensitivityResult",
    "SweepCandidate",
    "SweepResult",
    "expand_parameter_grid",
    "run_parameter_sweep",
    "run_sensitivity_analysis",
    "run_sma_crossover_sensitivity",
    "run_sma_crossover_sweep",
]
