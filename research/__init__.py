"""Vectorized research utilities that feed the authoritative event engine.

The ``research`` package is intentionally separate from ``backtesting``:

* vectorized indicators and signal builders are fast research tools;
* immutable signal plans are replayed by ``ScheduledSignalStrategy``;
* every candidate is evaluated by the event-driven backtesting engine, which
  remains the sole source of orders, executions, accounting, and metrics.
"""

from .indicators import ema, rsi, sma
from .ranking import (
    DEFAULT_RANKING_CRITERIA,
    DEFAULT_TIE_BREAKERS,
    RankedCandidate,
    RankingCriterion,
    normalize_ranking_config,
    rank_candidates,
    resolve_candidate_metric,
)
from .signals import (
    SmaCrossoverParams,
    generate_sma_crossover_signals,
    validate_signal_alignment,
)
from .sweep import (
    SensitivityPoint,
    SensitivityResult,
    SweepCandidate,
    SweepResult,
    expand_parameter_grid,
    run_parameter_sweep,
    run_sensitivity_analysis,
    run_sma_crossover_sensitivity,
    run_sma_crossover_sweep,
)

__all__ = [
    "DEFAULT_RANKING_CRITERIA",
    "DEFAULT_TIE_BREAKERS",
    "RankedCandidate",
    "RankingCriterion",
    "SensitivityPoint",
    "SensitivityResult",
    "SmaCrossoverParams",
    "SweepCandidate",
    "SweepResult",
    "ema",
    "expand_parameter_grid",
    "generate_sma_crossover_signals",
    "normalize_ranking_config",
    "rank_candidates",
    "resolve_candidate_metric",
    "rsi",
    "run_parameter_sweep",
    "run_sensitivity_analysis",
    "run_sma_crossover_sensitivity",
    "run_sma_crossover_sweep",
    "sma",
    "validate_signal_alignment",
]
