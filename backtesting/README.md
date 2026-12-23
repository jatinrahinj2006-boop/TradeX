# TradeX Backtesting Engine

Standalone, deterministic, event-driven backtesting subsystem for TradeX. It has no dependency on the AI agents, LLM providers, backend API, or frontend.

## Quick start

```python
import pandas as pd

from backtesting import (
    BacktestConfig,
    CommissionConfig,
    SlippageConfig,
    SmaCrossoverConfig,
    SmaCrossoverStrategy,
    run_backtest,
)

data = pd.DataFrame(
    {
        "timestamp": pd.date_range("2024-01-01", periods=3, freq="D", tz="UTC"),
        "open": [100.0, 101.0, 102.0],
        "high": [101.0, 102.0, 103.0],
        "low": [99.0, 100.0, 101.0],
        "close": [100.0, 101.0, 102.0],
        "volume": [1000.0, 1000.0, 1000.0],
    }
)

strategy = SmaCrossoverStrategy(
    SmaCrossoverConfig(fast_window=10, slow_window=30, trade_size=100)
)
config = BacktestConfig(
    initial_capital=100_000.0,
    commission=CommissionConfig(model="fixed", fixed_amount=1.0),
    slippage=SlippageConfig(bps=5.0),
)

result = run_backtest(data, strategy, config, symbol="EXAMPLE")
payload = result.to_dict()  # JSON-compatible dictionary
```

Run the reproducible example:

```bash
python -m examples.backtesting.run_sma_crossover
```

The example uses deterministic synthetic data and produces `final_equity = 9987.0`, one closed trade with gross P&L `-11.0` and net P&L `-13.0`.

## Input data contract

`run_backtest` requires a pandas `DataFrame` with these columns:

- `timestamp`
- `open`
- `high`
- `low`
- `close`
- `volume`

Validation rules:

- Data must not be empty.
- Timestamps must be parseable, strictly increasing, and unique.
- Naive timestamps are interpreted as UTC; all timestamps are normalized to UTC and explicitly quantized to microseconds (matching Python `datetime` precision) before uniqueness checks and provenance hashing.
- Boolean timestamp values are rejected. Numeric timestamp columns (epoch integers/floats) are rejected unless an explicit `timestamp_unit` (`D`, `h`, `m`, `s`, `ms`, `us`, `ns`) is supplied; numeric timestamps are never silently treated as nanoseconds. `timestamp_unit` is rejected for non-numeric timestamp columns.
- Boolean values in `open`, `high`, `low`, `close`, or `volume` are rejected even when represented as Python booleans in object columns.
- Duplicate required column names are rejected.
- Prices must be finite and positive.
- Volume must be finite and non-negative.
- `high` must be at least `open`, `close`, and `low`.
- `low` must be at most `open`, `close`, and `high`.
- Missing values and non-finite values are rejected.
- Rows are never sorted automatically.
- Gaps are detected when a timestamp delta is greater than or equal to `gap_factor * median_delta`; a single missing regular interval is therefore detected at the default `gap_factor=2.0`. Missing intervals are counted from the expected grid and never filled.
- `gap_policy` is preserved: `GapPolicy.WARN` emits `DATA_GAP` warnings; `GapPolicy.RAISE` fails validation.
- Gap detection defaults to a continuous 24/7 calendar. For daily stock-market-style data set `market_calendar="weekdays"` or pass `WeekdayCalendar` (with optional explicit holidays). This is an explicit Mon-Fri calendar, not a full exchange calendar; holidays, half-days, and intraday sessions must be supplied explicitly or handled by a custom calendar.

Bar timestamp semantics: the source timestamp is stored on each bar and record. Execution eligibility is enforced by `bar_index`, not by timestamp arithmetic. A signal produced at the close of bar `i` is eligible only at bar `i + 1`.

## Public API

Primary imports:

```python
from backtesting import (
    BacktestConfig,
    CommissionConfig,
    SlippageConfig,
    SpreadConfig,
    GapPolicy,
    BacktestEngine,
    run_backtest,
    BacktestResult,
    BacktestStatus,
    SmaCrossoverConfig,
    SmaCrossoverStrategy,
    ScheduledSignalStrategy,
    SignalPlan,
    SignalSeries,
    SignalPlanError,
    Strategy,
    StrategyContext,
)
```

Lower-level interfaces are available under:

- `backtesting.data`: validation, provenance snapshots, feed, bounded views
- `backtesting.strategy`: strategy protocol, indicators, reference strategy, immutable signal plans/series, and scheduled signal replay
- `backtesting.orders`: order manager and order lifecycle
- `backtesting.execution`: execution simulator, commissions, price adjustments
- `backtesting.portfolio`: portfolio accounting and snapshots
- `backtesting.performance`: performance metrics
- `backtesting.result`: stable `BacktestResult` contract

## Configuration

`BacktestConfig` contains every explicit trading assumption:

```python
BacktestConfig(
    initial_capital=100_000.0,
    commission=CommissionConfig(model="percent", rate=0.0005, minimum=1.0),
    slippage=SlippageConfig(bps=2.0, per_share=0.0),
    spread=SpreadConfig(half_spread_bps=1.0),
    periods_per_year=252.0,
    risk_free_rate_annual=0.0,
    gap_policy=GapPolicy.WARN,
    gap_factor=2.0,
    market_calendar="continuous",  # or "weekdays" for Mon-Fri stock sessions
    max_open_orders_per_symbol=1,
    cash_tolerance=1e-9,
    quantity_tolerance=1e-9,
    bar_frequency=None,  # optional explicit BarFrequency assertion
    timestamp_unit=None,  # required for numeric timestamp columns
)
```

Nested configuration objects (`commission`, `slippage`, `spread`) are type-validated and invalid types raise `ConfigurationError` immediately.

Annualization consistency:

- `periods_per_year` is checked against the observed median bar spacing. Daily bars accept 200-400 (for example 252 stock sessions or 365 calendar days), hourly bars 500-20,000, minute bars 20,000-600,000, and weekly bars 20-100.
- A mismatch raises `ConfigurationError` instead of silently applying daily 252 defaults to minute or weekly data.
- `bar_frequency` may explicitly assert the observed class; a contradiction raises `ConfigurationError`.
- With only one bar there is insufficient timestamp evidence to verify frequency, so the engine emits `ANNUALIZATION_FREQUENCY_UNVERIFIED` rather than inventing a frequency.
- Crypto 24/7 and stock-session conventions differ (for example minute data commonly uses 525,600 for 24/7 crypto versus 98,280 for 252 sessions x 390 minutes); configure `periods_per_year` explicitly for the intended convention.

Commission models:

- `model="none"`: all commission fields must be zero.
- `model="fixed"`: `fixed_amount` must be positive; `rate` and `minimum` must be zero.
- `model="percent"`: `rate` must be positive; `fixed_amount` must be zero; `minimum` is optional.

## Implementing a strategy

A strategy implements the `Strategy` protocol:

```python
from backtesting import Signal, SignalAction, StrategyContext


class MyStrategy:
    strategy_id = "my_strategy"

    def on_start(self) -> None:
        self._armed = True

    def on_bar(self, context: StrategyContext):
        # Only data through context.bar_index is visible here.
        close = context.close
        if self._armed and close > 100.0 and context.position_quantity == 0:
            self._armed = False
            return (
                Signal(
                    symbol=context.symbol,
                    action=SignalAction.BUY,
                    timestamp=context.timestamp,
                    bar_index=context.bar_index,
                    quantity=10.0,
                    reason="breakout",
                ),
            )
        return ()

    def on_finish(self) -> None:
        pass
```

Strategy contract:

- `strategy_id` must be a non-empty string.
- `on_start()` is called before the first bar and must reset any state so a strategy instance can be reused safely.
- `on_bar(context)` may return `None`, one `Signal`, or a sequence of `Signal`.
- Every emitted signal must match the current symbol, `bar_index`, and timestamp.
- Signals are intents, not orders. Orders are created by the order manager.
- `HOLD` signals are ignored by order management.
- BUY signals require an explicit positive quantity.
- SELL signals with no quantity close the current long position.
- Strategies see only a bounded `MarketDataView`; accessing a future bar raises `LookAheadError`.

## Precomputed signal replay and validated-data reuse

For hybrid research workflows, `backtesting` provides immutable scheduling
contracts without changing the event loop or accounting model:

- `SignalPlan` captures one bar-aligned intent (`bar_index`, timezone-aware
  `timestamp`, `symbol`, `action`, `quantity`, `reason`, `strategy_id`, and
  recursively frozen `parameter_provenance`).
- `SignalSeries` contains an ordered tuple of plans plus symbol, strategy ID,
  frozen parameter provenance, optional dataset SHA-256, and optional bar count.
  Invalid plans, duplicate/out-of-order indices or timestamps, and mismatched
  symbol/strategy metadata raise `SignalPlanError`.
- `SignalSeries.validate_against(validated_data)` enforces exact dataset
  alignment: symbol, hash, bar count, indices, and timestamps.
- `ScheduledSignalStrategy` implements the `Strategy` protocol by replaying only
  the plan scheduled for the current bar. It never reads market prices or
  performs accounting. The engine calls its optional `validate_data(validated)`
  hook before bar 0, so dataset mismatches fail before execution. By default it
  suppresses duplicate/pyramiding BUY entries; `reject_pyramiding=False`
  explicitly allows them. Signals still go through the normal OMS, execution,
  portfolio, and results path.
- `BacktestEngine.run_validated(validated, strategy, config)` allows a sweep to
  validate data once and reuse it. Each call still creates a fresh feed,
  portfolio, order manager, execution simulator, and strategy lifecycle state;
  the validated frame is copied by the feed. `gap_policy=GapPolicy.RAISE` still
  rejects validated data containing gaps.

The separate `research` package builds causal vectorized SMA/EMA/RSI indicators,
vectorized SMA signals, parameter sweeps, sensitivity analysis, and deterministic
ranking on top of these contracts. See `research/README.md`. The event-driven
engine remains the sole authoritative source for all executions, accounting,
costs, equity curves, and metrics; research outputs are scheduling inputs only.

## Engine event sequence

For each chronological bar `i`:

1. Receive validated bar `i`.
2. **Open phase**: execute pending orders eligible for bar `i` at bar `i` open.
3. Validate execution against available cash and position.
4. Apply the fill atomically to portfolio accounting.
5. Record execution and update order lifecycle.
6. **Close phase**: expose bars `0..i` to the strategy, update indicators, evaluate signals.
7. Convert signals into orders eligible at bar `i + 1`.
8. Mark open positions at bar `i` close and record an equity point.
9. Continue to the next bar.

Pending orders still open after the final bar are marked `EXPIRED` and produce a warning. Open positions are marked at the final close and produce an `UNCLOSED_POSITION` warning.

## Execution and accounting conventions

- Execution model: next-bar-open market orders, full fills only.
- BUY execution price is adversely adjusted upward; SELL execution price is adversely adjusted downward.
- Total price adjustment uses `slippage_bps + half_spread_bps` plus fixed per-share slippage.
- Slippage and spread are embedded in execution prices.
- `total_slippage` is the sum of `quantity * abs(execution_price - reference_open_price)` and includes the configured half-spread.
- Commissions are charged separately and deducted from cash.
- Gross P&L uses execution prices; net P&L subtracts commissions only. Slippage is not deducted a second time.
- Entry commissions are allocated proportionally when a long position is partially or fully closed.
- Equity is `cash + market value of open positions`.
- Long-only initially. Selling more than the held position is rejected.
- Cash tolerance and quantity tolerance are separate. `cash_tolerance` governs cash comparisons and small negative-cash normalization; `quantity_tolerance` governs tiny floating-point quantity equality/clipping. Oversells beyond quantity tolerance are rejected, tiny overshoots within quantity tolerance are clipped to the held quantity, and residual quantities are preserved rather than dropped as zero.
- Every fill must pass cash/position invariants before accounting state is mutated.
- `MarketDataView` owns isolated, read-only copies of only the visible bar prefix. Public future access raises `LookAheadError`; private mutation cannot change feed storage. Python in-process strategies are trusted code, not a security sandbox.

## Result contract

`BacktestResult` contains:

- `run_id`
- `strategy_id`
- `initial_capital`
- `final_equity`
- `equity_curve`
- `trades`
- `orders`
- `executions`
- `total_return`
- `total_fees`
- `total_slippage`
- `total_pnl` — `final_equity - initial_capital`; includes open-position mark-to-market and fees
- `realized_pnl_gross` — closed-trade P&L using execution prices (slippage/spread embedded)
- `realized_pnl_net` — closed-trade P&L minus allocated commissions (slippage not deducted twice)
- `total_costs` — `total_fees + total_slippage` (slippage/spread embedded in prices)
- `assumptions` — read-only provenance view; nested mappings/lists are frozen and `to_dict()` returns a mutable deep copy
- `warnings`
- `status`
- `metrics`
- `data_snapshot`
- `open_positions`

`BacktestResult.to_dict()` returns a JSON-compatible nested dictionary suitable for backend APIs and the future dashboard. `BacktestResult` instances are frozen, and `result.assumptions` is recursively protected with read-only mappings/tuples so callers cannot mutate engine provenance; serialization produces a fresh mutable dictionary.

Provenance in `assumptions` includes `engine_version`, `validator_version`, `strategy_id`, optional `strategy_version`, `strategy_class`, `strategy_config`, `symbol`, timestamp precision/unit, tolerances, market calendar, bar frequency, and explicit P&L/cost definitions.

`status` is one of:

- `completed`
- `completed_with_warnings`
- `failed` (reserved; the current engine raises structured exceptions rather than returning a fabricated failed result)

Nested records:

- `OrderRecord`: order ID, side, type, quantity, timestamps, eligibility bar, status, fill details, rejection reason.
- `ExecutionRecord`: execution ID, order ID, bar/index/timestamp, reference price, execution price, slippage, notional, commission.
- `TradeRecord`: closed long round-trip details with gross/net P&L and allocated commissions/slippage.
- `EquityPoint`: timestamp, bar index, cash, market value, equity, peak equity, drawdown.
- `WarningRecord`: code, message, optional bar/timestamp, structured context.
- `PositionSnapshot`: marked open position details used by Risk Gate consumers.

## Metrics

- `total_return = final_equity / initial_capital - 1`
- `CAGR = (final_equity / initial_capital) ** (1 / years) - 1`, where `years = return_observations / periods_per_year`
- Equity observations are `[initial_capital] + bar-close equities`
- Period returns are consecutive simple equity returns
- Annualized volatility uses sample standard deviation (`ddof=1`) multiplied by `sqrt(periods_per_year)`
- Risk-free per-period rate is `(1 + annual_rate) ** (1 / periods_per_year) - 1`
- Sharpe ratio uses mean excess period return divided by sample standard deviation, multiplied by `sqrt(periods_per_year)`
- Maximum drawdown is the minimum `equity / running_peak - 1`, initialized with initial capital; reported as a negative decimal
- Win rate and profit factor use closed trade net P&L
- Profit factor is `sum(winning net P&L) / abs(sum(losing net P&L))`

Undefined metrics are returned as `None` with structured warnings rather than fabricated numbers:

- insufficient return observations
- zero return variance
- no closed trades
- profit factor with no losing trades
- empty equity curve
- non-finite initial capital, final equity, equity-curve values, trade P&L, fees, or slippage (direct public `compute_performance` inputs are validated rather than crashing or emitting misleading values)

## Determinism

- No random execution or engine-side randomness.
- Deterministic sequential IDs: `ORD-000001`, `EXEC-000001`, `TRD-000001`.
- Deterministic default `run_id` derived from symbol, engine version, validator version, strategy ID/version/class/config, backtest config, and canonical data hash.
- Custom strategy provenance is captured explicitly before execution: `strategy.config` if present, else `strategy.get_config()`, else deterministic serializable public instance parameters (private attributes and callables excluded). Runtime state is not included.
- Callers may provide an explicit `run_id`.
- Identical inputs and configuration produce identical serialized results.
- Data provenance in `data_snapshot` includes a canonical SHA-256 hash and gap metadata.

## Downstream integration

Backend / Risk Gate / UI should consume `BacktestResult.to_dict()` or typed fields directly. Do not ask the engine to accept externally computed performance numbers. The engine independently computes trades, executions, costs, accounting, and metrics.

Recommended integration fields:

- `result.metrics` / `payload["metrics"]` for dashboard cards
- `result.equity_curve` for charting
- `result.trades`, `result.orders`, `result.executions` for tables
- `result.assumptions` for execution-assumption display
- `result.warnings` for diagnostics panels
- `result.data_snapshot` for data provenance
- `result.open_positions` for downstream Risk Gate checks
- `result.status` for completion state

## Testing

```bash
python -m pytest tests/backtesting tests/frontend -q -p no:cacheprovider
```

Tests cover validation, indicators, SMA signals, order lifecycle, next-bar execution, commissions, slippage, accounting, metrics, invalid orders, insufficient cash, deterministic serialization, partial sells, look-ahead traps, the manually calculated example, regression tests for the documented audit defects (`tests/backtesting/test_p1_remediation.py`, `tests/backtesting/test_p2_remediation.py`, `tests/backtesting/test_stage3_reconciliation.py`, and `tests/frontend/test_dashboard_behavior.py`), and hybrid research/scheduled-replay parity (`tests/backtesting/test_signal_plan_scheduled.py`, `tests/backtesting/test_research_sweep_ranking.py`, and `tests/backtesting/test_stage5_parity.py`). The defect-to-test mapping is in `backtesting/DEFECT_TEST_MAPPING.md`. The remediation and hybrid-architecture final report is in `backtesting/STAGE6_FINAL_REPORT.md`.

## Explicit limitations

This engine does not claim to solve or implement:

- limit orders, stop orders, partial fills, or active cancellations
- short selling
- multi-instrument portfolio simulation
- corporate actions, dividends, splits, or total-return adjustments
- survivorship bias or historical universe selection
- intrabar price paths
- latency, order-book effects, market impact, or liquidity constraints
- borrow fees, funding rates, or taxes
- calibrated slippage/liquidity models beyond configured price adjustments
- gap detection in datasets with too few bars to infer a normal interval

These limitations must remain explicit in any downstream display or research conclusion.
