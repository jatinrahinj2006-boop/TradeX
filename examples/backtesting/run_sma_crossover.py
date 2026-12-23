"""Reproducible deterministic SMA-crossover backtest example.

Run from the repository root with:

    python -m examples.backtesting.run_sma_crossover
"""

from __future__ import annotations

import json

import pandas as pd

from backtesting import (
    BacktestConfig,
    BacktestResult,
    CommissionConfig,
    SlippageConfig,
    SmaCrossoverConfig,
    SmaCrossoverStrategy,
    run_backtest,
)


def build_example_data() -> pd.DataFrame:
    """Return a deterministic 10-bar daily OHLCV dataset."""

    closes = [10.0, 9.0, 8.0, 7.0, 9.0, 11.0, 12.0, 13.0, 10.0, 8.0]
    opens = [closes[0], *closes[:-1]]
    highs = [max(open_, close) + 0.5 for open_, close in zip(opens, closes)]
    lows = [min(open_, close) - 0.5 for open_, close in zip(opens, closes)]
    return pd.DataFrame(
        {
            "timestamp": pd.date_range("2024-01-01", periods=len(closes), freq="D", tz="UTC"),
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": [1000.0] * len(closes),
        }
    )


def run_example() -> BacktestResult:
    """Run the documented reproducible example and return its result."""

    data = build_example_data()
    strategy = SmaCrossoverStrategy(
        SmaCrossoverConfig(fast_window=2, slow_window=3, trade_size=10.0)
    )
    config = BacktestConfig(
        initial_capital=10_000.0,
        commission=CommissionConfig(model="fixed", fixed_amount=1.0),
        slippage=SlippageConfig(per_share=0.05),
        periods_per_year=252.0,
        risk_free_rate_annual=0.0,
    )
    return run_backtest(data, strategy, config, symbol="SYNTHETIC")


def main() -> None:
    result = run_example()
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
