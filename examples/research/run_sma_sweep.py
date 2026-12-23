"""Reproducible deterministic SMA parameter sweep example.

Run from the repository root with:

    python -m examples.research.run_sma_sweep

The event-driven backtesting engine remains the sole source of orders,
executions, accounting, and metrics. This example only schedules vectorized
signals and ranks the engine-produced results with explicit criteria.
"""

from __future__ import annotations

import json

import pandas as pd

from backtesting import (
    BacktestConfig,
    CommissionConfig,
    SlippageConfig,
)
from research import (
    RankingCriterion,
    SweepResult,
    run_sma_crossover_sweep,
)


def build_example_data() -> pd.DataFrame:
    """Return a deterministic 20-bar daily OHLCV dataset with several crosses."""

    closes = [
        10.0, 9.0, 8.0, 7.0, 9.0, 11.0, 12.0, 13.0, 10.0, 8.0,
        7.0, 9.0, 12.0, 13.0, 11.0, 9.0, 8.0, 10.0, 11.0, 12.0,
    ]
    opens = [closes[0], *closes[:-1]]
    highs = [max(open_, close) + 0.5 for open_, close in zip(opens, closes)]
    lows = [min(open_, close) - 0.5 for open_, close in zip(opens, closes)]
    return pd.DataFrame(
        {
            "timestamp": pd.date_range(
                "2024-01-01", periods=len(closes), freq="D", tz="UTC"
            ),
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": [1000.0] * len(closes),
        }
    )


def run_example() -> SweepResult:
    """Run the documented deterministic sweep and return its ranked result."""

    data = build_example_data()
    config = BacktestConfig(
        initial_capital=10_000.0,
        commission=CommissionConfig(model="fixed", fixed_amount=1.0),
        slippage=SlippageConfig(per_share=0.02),
        periods_per_year=252.0,
    )
    return run_sma_crossover_sweep(
        data,
        symbol="SYNTHETIC",
        config=config,
        fast_windows=(1, 2),
        slow_windows=(3, 4),
        trade_sizes=(5.0, 10.0),
        criteria=[
            RankingCriterion("total_return", "max"),
            RankingCriterion("sharpe_ratio", "max"),
        ],
        tie_breakers=[RankingCriterion("trade_count", "min")],
    )


def build_summary(sweep: SweepResult) -> dict:
    """Return a compact deterministic JSON-safe summary for display/tests."""

    best = sweep.best
    assert best is not None
    return {
        "data_sha256": sweep.data_snapshot.sha256,
        "candidate_count": len(sweep.candidates),
        "criteria": [
            {"metric": criterion.metric, "direction": criterion.direction}
            for criterion in sweep.criteria
        ],
        "tie_breakers": [
            {"metric": criterion.metric, "direction": criterion.direction}
            for criterion in sweep.tie_breakers
        ],
        "best": {
            "candidate_index": best.candidate_index,
            "run_id": best.result.run_id,
            "parameters": dict(best.parameters),
            "final_equity": best.result.final_equity,
            "total_return": best.result.total_return,
            "total_pnl": best.result.total_pnl,
            "metrics": best.result.metrics.to_dict(),
            "signal_provenance": sweep.to_dict()["candidates"][
                best.candidate_index
            ]["parameter_provenance"]["signal_provenance"],
        },
        "ranking": sweep.to_dict()["ranking"],
    }


def main() -> None:
    sweep = run_example()
    print(json.dumps(build_summary(sweep), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
