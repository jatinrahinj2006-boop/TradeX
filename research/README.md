# TradeX Research Package

`research` is a separate vectorized research layer for TradeX. It provides fast
causal indicators, precomputed signal generation, immutable signal schedules,
parameter sweeps, one-at-a-time sensitivity analysis, and deterministic ranking.

## Authority boundary

The event-driven `backtesting` engine remains the **sole authoritative source**
for orders, executions, portfolio accounting, commissions, slippage, equity
curves, trades, and final performance metrics.

The research package never implements a second portfolio accounting model and
never presents vectorized estimates as backtest results. Every research
candidate is evaluated by a fresh `BacktestEngine` run using immutable inputs.
Vectorized indicators and signals are scheduling inputs only.

## Modules

### `research.indicators`

Pure causal NumPy/pandas functions aligned to their input with `NaN` warm-up:

- `sma(values, window)`: simple moving average over trailing windows.
- `ema(values, window)`: causal exponential moving average with
  `alpha = 2 / (window + 1)`, seeded with the first observation and available
  from bar 0.
- `rsi(values, window=14)`: Wilder's Relative Strength Index. The first `window`
  price changes seed average gain/loss; positions before index `window` are
  `NaN`. Flat prices (zero average gain and zero average loss) return `50.0`;
  average loss of zero with positive gain returns `100.0`; the converse returns
  `0.0`.

At output index `i`, each function depends only on inputs through index `i`.
Future observations are never shifted backwards.

### `research.signals`

`SmaCrossoverParams(fast_window, slow_window, trade_size)` validates SMA
crossover parameters.

`generate_sma_crossover_signals(validated_data, params, strategy_id=...)`
computes crossover masks vectorized from the causal SMA arrays and returns an
immutable `SignalSeries`. It mirrors `SmaCrossoverStrategy`:

- `BUY` on an upward fast/slow SMA cross while flat, with `trade_size` quantity.
- `SELL` on a downward cross while long, with `quantity=None` (close position).
- `HOLD` with reason `no_crossover` on other bars from the first bar where the
  slow window is fully warmed up.

`validate_signal_alignment(series, data)` and
`series.validate_against(validated_data)` enforce exact alignment: symbol,
dataset SHA-256, bar count, bar indices, and every scheduled timestamp must
match. Mismatches raise `SignalPlanError`.

Signal timestamps are bar-close timestamps from the validated dataset. A signal
scheduled at bar `i` becomes eligible for order creation at bar `i` and can
execute no earlier than bar `i + 1`, enforced by the existing order manager and
engine.

### Immutable `SignalPlan` / `SignalSeries`

Both live under `backtesting.strategy` and are exported from `backtesting`:

- `SignalPlan` contains `bar_index`, timezone-aware `timestamp`, `symbol`,
  `action`, `quantity`, `reason`, `strategy_id`, and recursively frozen
  `parameter_provenance` (alias `parameters`). Invalid plans (negative/bool
  index, naive timestamp, blank identifiers, invalid action, non-positive or
  non-finite BUY quantity, HOLD with quantity, non-mapping provenance) raise
  `SignalPlanError`.
- `SignalSeries` contains `symbol`, `strategy_id`, a strictly increasing tuple
  of `SignalPlan`s, frozen `parameter_provenance`, optional `data_sha256`, and
  optional `bar_count`. Duplicate/reversed bar indices or timestamps, symbol or
  strategy mismatches, out-of-range indices, and invalid metadata are rejected.

### `backtesting.ScheduledSignalStrategy`

`ScheduledSignalStrategy(series, validate_against=..., reject_pyramiding=True)`
implements the existing `Strategy` protocol and replays a precomputed
`SignalSeries` without reading market data or touching accounting:

- Resets its cursor/state in `on_start()` so an instance can be safely reused.
- Emits only the plan scheduled for the current `context.bar_index` and verifies
  the current symbol and timestamp match exactly.
- Rejects bar index regressions, missed plans, and unconsumed plans at
  `on_finish()`.
- Implements an optional `validate_data(validated)` hook called by the engine
  before the first bar. This rejects a modified or mismatched dataset hash even
  if the caller did not pass `validate_against` explicitly.
- By default avoids duplicate/pyramiding entries: a scheduled BUY is suppressed
  while a long position exists or a previous BUY intent is still active.
  `reject_pyramiding=False` allows repeated entries while preserving normal OMS
  behavior.
- Returns an ordinary engine `Signal`, so `OrderManager`, `ExecutionSimulator`,
  `PortfolioAccounting`, and performance metrics are unchanged.

### `research.sweep`

`expand_parameter_grid(grid)` expands mapping grids deterministically (keys
sorted alphabetically, values in caller order) or preserves the order of a
sequence of parameter mappings.

`run_parameter_sweep(...)` evaluates a generic strategy factory over a grid:

- Accepts a `DataFrame` (validated once) or an existing `ValidatedMarketData`
  (reused without re-validation).
- Enforces a fresh strategy instance per candidate (a factory returning the same
  instance twice raises `ValueError`).
- Passes a deep copy of parameters to the factory while storing isolated frozen
  provenance.
- Runs every candidate through a fresh `BacktestEngine` via
  `engine.run_validated`, so feed, order manager, accounting, simulator, and
  strategy state are never shared.
- Captures candidate parameters, engine/validator versions, strategy class and
  config, data hash, and run ID in `SweepCandidate.parameter_provenance`.
- Ranks candidates using explicit configurable criteria and tie-breakers.

`run_sma_crossover_sweep(...)` sweeps vectorized SMA parameters through
`ScheduledSignalStrategy` replay. Invalid combinations with
`fast_window >= slow_window` are skipped. Each candidate stores its
`SignalSeries` and authoritative `BacktestResult`; parameter provenance is
embedded in both the signal series and engine assumptions.

`run_sensitivity_analysis(...)` and `run_sma_crossover_sensitivity(...)` vary
one parameter at a time around a baseline, reuse the baseline run when a
variation equals the baseline value, and report metric value, absolute delta,
and relative delta (`delta / abs(baseline_metric)` when baseline is non-zero).
Invalid SMA window ordering variations are skipped consistently with sweeps.

### `research.ranking`

`RankingCriterion(metric, direction="max")` accepts authoritative result fields
(`final_equity`, `total_pnl`, `total_costs`, ...) and metrics fields
(`sharpe_ratio`, `total_return`, `max_drawdown`, `trade_count`, ...), with
explicit `max` or `min` direction (aliases such as `asc`/`desc`/`higher`/
`lower` are normalized).

`rank_candidates(candidates, criteria=..., tie_breakers=...)` returns immutable
`RankedCandidate` entries with 1-based ranks and resolved criterion values.
Missing, `None`, `NaN`, or infinite metric values always sort last regardless of
criterion direction. Ties after all configured criteria and tie-breakers are
broken deterministically by canonical parameter provenance JSON and run ID.

## Reproducible example

```bash
python -m examples.research.run_sma_sweep
```

The example validates deterministic synthetic daily data once, runs a small SMA
parameter sweep, ranks candidates using explicit criteria, and prints a stable
JSON summary containing the best candidate, metrics, and provenance.

## Tests

```bash
python -m pytest tests/backtesting -q -p no:cacheprovider
```

Research-specific coverage includes causal indicator and signal checks,
immutability and invalid-plan rejection, exact dataset alignment, next-bar
execution, duplicate-entry prevention, state reuse/isolation, sweep determinism,
parameter sensitivity, ranking/tie-breaking, and Stage 5 parity between
`SmaCrossoverStrategy`, vectorized SMA signals, and `ScheduledSignalStrategy`
replay.

## Limitations

- Research indicators/signals are not accounting results; never display them as
  authoritative backtest performance.
- The vectorized SMA signal builder intentionally mirrors the reference
  long-only SMA crossover rule; it does not replace the event engine for new
  execution/accounting behavior.
- Strategies are trusted in-process Python code; look-ahead prevention is a
  contract enforced through bounded views and schedule alignment, not a
  security sandbox.
- Frontend/backend integration should still consume `BacktestResult.to_dict()`
  from the event engine.
