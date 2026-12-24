# TradeX Backtesting Remediation and Hybrid Research: Final Report

Date: 2026-12-23  
Branch: `backtesting-ui`  
Scope: existing TradeX event-driven backtesting engine, remediation Stages 1–3,
hybrid research preparation Stages 4–5, and Stage 6 documentation.

The existing event-driven architecture was preserved. No replacement engine and
no second portfolio-accounting implementation were introduced. The event-driven
`BacktestEngine` remains the sole authoritative source for orders, executions,
portfolio accounting, commissions, slippage, equity curves, trades, and final
performance metrics.

## Commit history for this sprint

| Stage | Commit | Summary |
| --- | --- | --- |
| Stage 1 | `53a3005` | Fix backtesting P1 defects and add regression tests |
| Stage 2 | `174d646` | Fix backtesting P2 provenance, validation, and frontend contract defects |
| Stage 3 | `6a8a976` | Add accounting reconciliation, mutation, and defect-to-test regression coverage |
| Stage 4 | `dbd445e` | Add vectorized research package and scheduled signal replay |
| Stage 5 | `b40c1c7` | Add hybrid parity tests and reproducible research sweep example |
| Stage 6 | this report | Final documentation and integration instructions |

No commits were pushed, merged, or moved to another branch. Pre-existing local
changes in `README.md`, `.env`, and `VantaForge/` were left untouched.

## 1. Defects fixed

### P1 correctness defects and before/after behavior

| P1 issue | Before | After |
| --- | --- | --- |
| **Gap detection boundary equality** | The validator flagged a gap only when `delta > gap_factor * median_delta`. With the default `gap_factor=2.0`, one missing regular interval produces `delta == 2 * median_delta` and was silently missed. | The boundary is now inclusive: gaps are checked when `delta >= gap_factor * median_delta` (`if delta < threshold: continue`). A single missing interval at the default factor is detected, and equality is covered by regression tests. |
| **Weekend / holiday false-positive gaps** | Gap detection assumed every timestamp interval was a continuous grid. Mon–Fri daily data flagged every normal weekend (and any holiday) as missing bars. | Calendar-aware gap detection was added in `backtesting/data/calendar.py`. `ContinuousCalendar` (24/7 default) remains backward compatible; `WeekdayCalendar` supports Mon–Fri sessions plus explicit holiday dates, and `BacktestConfig.market_calendar="weekdays"` wires it into validation. Weekends/holidays are skipped while genuinely missing trading days are detected. |
| **Incorrect missing-interval counts** | Missing intervals were estimated from `round(delta / bar_interval) - 1` with a minimum of one, which mis-stated counts across calendar gaps and could not skip non-trading days. | `TradingCalendar.missing_intervals(previous, next, interval_seconds)` counts expected bars on the calendar grid between timestamps. `DataGap.missing_intervals` now reflects multiple missing bars, single missing bars, and calendar-skipped weekends/holidays accurately. |
| **`MarketDataView` temporal isolation and mutation** | A view held references to the feed's full arrays and timestamps. Public future index access raised `LookAheadError`, but private array access could reach future values, and a strategy could mutate writable arrays and corrupt the feed or later bars. | `MarketDataFeed.view_through()` slices only the visible prefix. `MarketDataView` copies each visible column and timestamps, makes NumPy arrays read-only, wraps the column mapping in `MappingProxyType`, and returns copies from `history()`/`timestamps()`. Private mutation cannot alter feed storage or later bars; future public access still raises `LookAheadError`. |
| **Frequency-unaware annualization** | Any `periods_per_year` was accepted for any bar spacing, so the daily default `252` silently applied to minute or weekly data and distorted CAGR/volatility/Sharpe annualization. | `validate_annualization_frequency()` compares configured `periods_per_year` with observed median bar spacing. Coarse frequency classes are minute `20,000–600,000`, hourly `500–20,000`, daily `200–400`, weekly `20–100`. An optional `bar_frequency` assertion must match observed spacing. Contradictions raise `ConfigurationError`; a single bar cannot verify frequency and emits `ANNUALIZATION_FREQUENCY_UNVERIFIED` instead of inventing a match. |
| **Cash tolerance reused for quantity checks / oversell and residual loss** | One tolerance (`cash_tolerance`) governed cash checks, quantity comparisons, and residual zeroing in accounting, order manager, and simulator. A loose cash tolerance therefore allowed overselling; tolerance-close residual positions could be discarded; a small oversell could be credited cash for more shares than held. | `cash_tolerance` and `quantity_tolerance` are separate config/accounting/OMS/simulator parameters. Quantity tolerance governs only quantity comparisons and tiny overshoot clipping. Oversells beyond tolerance are rejected; tiny overshoots are clipped to the held quantity; accounting credits cash only for the actual closing quantity; residual positions are preserved unless `remaining_quantity <= 0`; buy/sell cash normalization and invariants are symmetric. `OrderManager` retains the legacy `tolerance=` alias but cannot combine it with `quantity_tolerance`. |
| **Nested configuration type errors** | Invalid nested `commission`, `slippage`, or `spread` objects were accepted by `BacktestConfig` and failed later with an `AttributeError` when engine code accessed nested fields. Calendar/frequency/timestamp-unit fields also lacked full validation. | `BacktestConfig.__post_init__` validates nested config types (`CommissionConfig`, `SlippageConfig`, `SpreadConfig`), calendar values, `bar_frequency`, `timestamp_unit`, and tolerances immediately, raising `ConfigurationError` with actionable messages. Data validation likewise rejects invalid calendar/gap/unit inputs as structured validation errors. |

### P2 provenance, validation, and frontend contract defects

- **Run identity provenance:** default `run_id` and `assumptions` now include
  `engine_version` and `validator_version` in addition to symbol, strategy ID,
  version, class, config, backtest config, and canonical data SHA-256.
- **Explicit custom strategy provenance:** `_safe_strategy_config` captures
  `strategy.config`, else `strategy.get_config()`, else a deterministic
  serializable copy of public instance configuration. Private/runtime state is
  excluded; strategy class/version/config are hashed into `run_id`.
- **Immutable result assumptions:** `BacktestResult` is frozen and
  `result.assumptions` is recursively read-only (mapping proxies and tuples).
  `result.to_dict()` returns a fresh mutable JSON-compatible copy.
- **Timestamp and OHLCV hardening:** numeric timestamp columns require an
  explicit `timestamp_unit`; boolean timestamps and boolean OHLCV values are
  rejected (including booleans in object columns); timestamps are normalized to
  UTC and quantized to microseconds before uniqueness checks, snapshots, bars,
  and hashing.
- **Non-finite performance inputs:** direct non-finite or invalid inputs to
  public performance functions return `None` metrics with structured warnings
  instead of crashing or producing fabricated numbers.
- **Frontend P&L/cost semantics:** the dashboard distinguishes realized net
  P&L (commissions only), total P&L (including open-position mark-to-market),
  and total costs (fees plus embedded slippage, not double-counted), backed by
  additive result fields `total_pnl`, `realized_pnl_gross`, `realized_pnl_net`,
  and `total_costs`.
- **Frontend payload validation:** top-level and nested equity, metrics, trades,
  orders, executions, warnings, positions, and snapshot fields are validated
  before replacing the current loaded result; invalid payloads preserve the
  previous result.
- **Equity chart spacing:** chart X positions use real timestamp spacing with
  index fallback only for unusable timestamps; hover selection follows
  timestamp positions.

## 2. Files modified or added

All paths are relative to the repository root.

### Backtesting engine and contracts

- `backtesting/__init__.py`
- `backtesting/config.py`
- `backtesting/engine.py`
- `backtesting/exceptions.py`
- `backtesting/models.py`
- `backtesting/result.py`
- `backtesting/README.md`
- `backtesting/DEFECT_TEST_MAPPING.md`
- `backtesting/STAGE6_FINAL_REPORT.md` (this report)
- `backtesting/data/__init__.py`
- `backtesting/data/calendar.py` (new)
- `backtesting/data/feed.py`
- `backtesting/data/validator.py`
- `backtesting/execution/simulator.py`
- `backtesting/orders/manager.py`
- `backtesting/performance/metrics.py`
- `backtesting/portfolio/accounting.py`
- `backtesting/strategy/__init__.py`
- `backtesting/strategy/signal_plan.py` (new)
- `backtesting/strategy/scheduled.py` (new)
- `backtesting/strategy/sma_crossover.py`

### Research package and examples

- `research/__init__.py`
- `research/README.md`
- `research/indicators.py`
- `research/signals.py`
- `research/sweep.py`
- `research/ranking.py`
- `examples/research/__init__.py`
- `examples/research/run_sma_sweep.py`

### Frontend

- `frontend/backtesting/README.md`
- `frontend/backtesting/app.js`
- `frontend/backtesting/sample-result.js`

### Tests

- `tests/backtesting/test_p1_remediation.py`
- `tests/backtesting/test_p2_remediation.py`
- `tests/backtesting/test_stage3_reconciliation.py`
- `tests/backtesting/test_signal_plan_scheduled.py`
- `tests/backtesting/test_research_indicators.py`
- `tests/backtesting/test_research_sweep_ranking.py`
- `tests/backtesting/test_research_example.py`
- `tests/backtesting/test_stage5_parity.py`
- `tests/frontend/test_dashboard_behavior.py`

## 3. New hybrid architecture

```text
Research layer (vectorized, scheduling only)
  research.indicators       causal SMA / EMA / RSI
  research.signals          vectorized SMA crossover -> SignalSeries
  research.sweep            grids, fresh-strategy sweeps, sensitivity
  research.ranking          explicit criteria, tie-breakers, deterministic order
            |
            v
Immutable scheduling contract (backtesting.strategy)
  SignalPlan                one bar-aligned intent + provenance
  SignalSeries              ordered plans + dataset hash/bar count + provenance
  ScheduledSignalStrategy   replay current bar only; no accounting
            |
            v
Authoritative event-driven engine (unchanged event sequence)
  BacktestEngine.run / run_validated
    -> OrderManager -> ExecutionSimulator -> PortfolioAccounting
    -> equity curve -> PerformanceMetrics -> BacktestResult
            |
            v
Stable result contract / frontend dashboard
  BacktestResult.to_dict() -> backend / Risk Gate / frontend
```

Architectural guarantees:

- The event loop still executes eligible prior orders at bar open and evaluates
  strategy signals at bar close. Orders created at bar `i` are eligible at bar
  `i + 1` and cannot fill in the signal bar.
- `ScheduledSignalStrategy` emits ordinary `Signal` objects through the normal
  OMS path; it does not execute trades or compute portfolio state.
- Sweeps validate data once and reuse `ValidatedMarketData` through
  `BacktestEngine.run_validated()`, but each candidate receives a fresh
  strategy instance plus fresh feed, order manager, execution simulator, and
  portfolio accounting state.
- Research outputs never claim authoritative performance. Every sweep and
  sensitivity candidate carries an authoritative `BacktestResult` produced by
  the event engine.
- `SignalPlan`/`SignalSeries` are immutable (frozen dataclasses, tuples, and
  recursively frozen mappings), reject invalid plans, and enforce exact dataset
  alignment by symbol, SHA-256, bar count, index, and timestamp. The engine also
  calls the scheduled strategy's optional `validate_data(validated)` hook before
  bar 0 so mismatched datasets fail even when `validate_against` was not passed.
- Duplicate/pyramiding entries are suppressed by default in
  `ScheduledSignalStrategy`; `reject_pyramiding=False` is an explicit opt-in.
- Indicator and signal computations are causal; tests verify changed future
  observations cannot alter earlier prefixes.

## 4. API changes

### Additive or compatible changes

- `BacktestConfig` additive fields: `market_calendar`, `quantity_tolerance`,
  `bar_frequency` (`BarFrequency`), and `timestamp_unit`.
- New exports: `BarFrequency`, `ContinuousCalendar`, `WeekdayCalendar`,
  `TradingCalendar`, `validate_annualization_frequency`,
  `ScheduledSignalStrategy`, `SignalPlan`, `SignalSeries`, `SignalPlanError`.
- `validate_market_data(...)` accepts `calendar=` and `timestamp_unit=`.
- `BacktestEngine.run_validated(validated, strategy, config)` added for safe
  validated-data reuse.
- Optional strategy hook `validate_data(validated)` added; existing strategies
  without this method are unaffected.
- `BacktestResult` additive fields: `total_pnl`, `realized_pnl_gross`,
  `realized_pnl_net`, `total_costs`.
- `PortfolioAccounting`, `ExecutionSimulator`, and `OrderManager` accept
  `quantity_tolerance`; `OrderManager(tolerance=...)` remains as a legacy alias
  when used alone.
- `OrderManager` and simulator clip tiny quantity overshoots within quantity
  tolerance and reject larger oversells.
- New `research` package exports indicators, `SmaCrossoverParams`,
  `generate_sma_crossover_signals`, `validate_signal_alignment`,
  `RankingCriterion`, `RankedCandidate`, `rank_candidates`,
  `expand_parameter_grid`, `SweepCandidate`, `SweepResult`,
  `run_parameter_sweep`, `run_sma_crossover_sweep`, sensitivity types/functions,
  and `run_sensitivity_analysis`.
- Frontend sample and contract remain compatible; validation is stricter and
  P&L/cost labels are clearer.

### Intentional behavior changes callers should know

- Default `run_id` hashes changed because engine/validator versions and strategy
  class/config are now included. Callers needing an old identifier can pass an
  explicit `run_id`.
- Numeric timestamp columns now require an explicit `timestamp_unit`; boolean
  timestamp/OHLCV values are rejected.
- Timestamps are quantized to microseconds for identity/hash consistency.
- `periods_per_year` mismatches with observed bar frequency now raise
  `ConfigurationError` instead of silently running.
- Mon–Fri daily data intended as stock sessions should configure
  `market_calendar="weekdays"` (with holidays if needed); continuous crypto-style
  data keeps the default.
- `quantity_tolerance` now controls quantity checks; a loose `cash_tolerance` no
  longer permits overselling.

## 5. Hybrid research interfaces

### Indicators and vectorized signals

- `research.indicators.sma(values, window)`
- `research.indicators.ema(values, window)` — `alpha = 2 / (window + 1)`,
  seeded with first observation, causal from bar 0.
- `research.indicators.rsi(values, window=14)` — Wilder RSI seeded by the first
  `window` price changes; flat prices return 50, zero loss returns 100, zero gain
  returns 0.
- `research.signals.generate_sma_crossover_signals(validated_data, params)`
  returns an immutable `SignalSeries` aligned to bar closes.

### Scheduled replay and validated reuse

- `SignalPlan` fields: `bar_index`, `timestamp`, `symbol`, `action`, `quantity`,
  `reason`, `strategy_id`, frozen `parameter_provenance`.
- `SignalSeries.validate_against(validated_data)` enforces exact alignment.
- `ScheduledSignalStrategy(series, validate_against=..., reject_pyramiding=True)`
  replays only the current bar's plan through the normal OMS/engine.
- `BacktestEngine().run_validated(validated, strategy, config)` reuses validated
  data while creating isolated per-run engine/portfolio state.

### Sweeps, sensitivity, and ranking

- `run_parameter_sweep(data, strategy_factory, parameter_grid, config, ...)`
  - mapping grids expand with alphabetically sorted keys and caller value order;
  - a factory returning the same strategy instance twice is rejected;
  - parameters passed to the factory are deep-copied and stored provenance is
    isolated and frozen;
  - every candidate runs via the authoritative engine.
- `run_sma_crossover_sweep(data, config=..., fast_windows=..., slow_windows=...,
  trade_sizes=...)` generates vectorized schedules, skips invalid
  `fast_window >= slow_window` combinations, and preserves signal/parameter
  provenance.
- `run_sensitivity_analysis(...)` and `run_sma_crossover_sensitivity(...)`
  perform deterministic one-at-a-time analysis around a baseline, reusing the
  baseline candidate for unchanged values and reporting absolute and relative
  metric deltas.
- `RankingCriterion(metric, direction="max"|"min")`, explicit
  `criteria`/`tie_breakers`, `None`/non-finite values always last, deterministic
  fallback by canonical provenance JSON and run ID.

## 6. Reproducible examples

Run the event-engine example:

```bash
python -m examples.backtesting.run_sma_crossover
```

Expected deterministic summary: one closed trade, `final_equity = 9987.0`,
gross P&L `-11.0`, net P&L `-13.0` (plus fees/slippage consistent with the
documented example).

Run the research sweep example:

```bash
python -m examples.research.run_sma_sweep
```

It validates a deterministic 20-bar daily dataset once, runs an 8-candidate SMA
sweep, and prints a stable JSON summary containing the best candidate,
metrics, signal provenance, and ranking. In the current environment the best
candidate is `fast_window=1, slow_window=3, trade_size=10.0` with deterministic
run ID `bt-1a082bf1c1a7a807` and `final_equity = 10044.0`.

Run all tests:

```bash
python -m pytest tests/backtesting tests/frontend -q -p no:cacheprovider
```

## 7. Test count and results

Final verification:

- `tests/backtesting` + `tests/frontend`: **220 passed** in **0.53s**
  (165 test functions expanded by parametrization).
- The original 99-test suite remained passing throughout the sprint and is
  included in the final 220 passing cases.
- Frontend static audit (`VantaForge/scripts/ui_static_audit.py
  frontend/backtesting`): **Issues: 0**.
- Stage 3 reconciliation and mutation coverage was added in `6a8a976` while the
  suite stood at 159 passing cases; research and parity coverage brought the
  final count to 220.

Coverage includes:

- All P1 and P2 defect regressions, including accounting reconciliation, cash
  vs quantity tolerance behavior, future-mutation isolation, deterministic
  repeated runs, frontend contract behavior, and Node-backed dashboard tests.
- Immutable signal plans/series and invalid-plan rejection.
- Exact dataset alignment mismatch rejection (symbol, SHA-256, bar count,
  index, timestamp) before execution.
- Next-bar execution, no same-bar fill, no future leakage, duplicate-entry
  prevention, strategy reuse state reset, and validated-data reuse safety.
- Deterministic sweep results, fresh-strategy isolation, parameter provenance,
  sensitivity deltas, ranking criteria/tie-breakers, and missing metric
  handling.
- Stage 5 parity across three SMA parameter sets: `SmaCrossoverStrategy`
  emitted signals, vectorized SMA `SignalPlan`s, and `ScheduledSignalStrategy`
  replay produce identical order/execution/trade/equity/metric timing and
  results.

The complete defect-to-test map is maintained in
`backtesting/DEFECT_TEST_MAPPING.md`.

## 8. Integration instructions

### Backend / API integration

1. Accept OHLCV data matching the input contract, including explicit
   `timestamp_unit` for numeric timestamps.
2. Run `run_backtest(...)` for single runs, or
   `validate_market_data(...)` once followed by
   `BacktestEngine().run_validated(...)` for multi-candidate server batches.
3. Return `result.to_dict()` as the stable JSON payload. Do not recompute or
   overwrite engine trades, equity curves, costs, or metrics in backend code.
4. Surface `result.status`, `result.warnings`, `result.assumptions`, and
   `result.data_snapshot` so consumers can audit data gaps, annualization
   assumptions, and model provenance.
5. For custom strategies, expose deterministic configuration via `.config` or
   `get_config()` so run IDs and provenance are explicit.

### Risk Gate integration

Use authoritative result fields:

- `open_positions` for remaining exposure and mark-to-market state;
- `assumptions` for execution model, costs, tolerances, calendar, and
  annualization conventions;
- `warnings` for data gaps, rejected orders, expired pending orders, unclosed
  positions, and undefined metrics;
- `total_pnl`, `realized_pnl_net`, `total_costs`, `total_fees`, and
  `total_slippage` with documented conventions: execution prices embed
  slippage/spread; net realized P&L subtracts commissions only; total P&L
  includes open positions and fees.

### Frontend integration

- Feed only authoritative `BacktestResult.to_dict()` payloads into the
  dashboard.
- Keep nested payload validation before replacing displayed state; invalid
  payloads must not overwrite the last valid result.
- Preserve explicit P&L/cost labeling: realized net P&L vs total P&L vs total
  costs.
- Use timestamps for equity-chart spacing and display applicable limitations
  from `result.assumptions` and `warnings`.

### Research / hybrid workflow integration

1. Validate the dataset once with `validate_market_data(...)` or pass a
   `DataFrame` directly to a sweep with `symbol`.
2. Generate signals with `generate_sma_crossover_signals(...)` or construct
   validated immutable `SignalSeries` objects.
3. Replay through `ScheduledSignalStrategy` and the event engine—never treat
   vectorized signals/indicators as accounting or performance results.
4. Run batch studies with `run_sma_crossover_sweep(...)` or
   `run_parameter_sweep(...)`; always provide explicit ranking criteria and
   tie-breakers for production ranking decisions.
5. Preserve candidate `parameter_provenance`, `run_id`, `data_sha256`, engine
   and validator versions when exporting research rankings.

## 9. Remaining limitations

These limitations remain explicit and unchanged in the authoritative engine and
research layer:

- No limit/stop orders, partial fills, active cancellations, short selling, or
  multi-instrument portfolio simulation.
- No corporate actions, dividends, splits, total-return adjustments,
  survivorship-bias handling, or historical universe selection.
- No intrabar price paths, latency, order-book effects, market impact, or
  liquidity constraints.
- No borrow fees, funding rates, taxes, or calibrated slippage/liquidity models
  beyond configured price adjustments.
- `WeekdayCalendar` models daily Mon–Fri sessions with optional explicit
  holidays; it is not a full exchange calendar (no intraday sessions, half-days,
  or exchange-specific calendars). Custom `TradingCalendar` implementations can
  be supplied.
- Gap detection cannot infer a normal interval from a single bar and emits a
  warning rather than inventing one.
- Research indicators/signals cover the vectorized SMA research path; EMA/RSI
  and ranking/sweep primitives are available, but no additional strategy or
  second accounting model was added.
- Sweeps run sequentially and determine ranking only from finite numeric
  authoritative result/metric fields; missing metrics sort last.
- Look-ahead protections are contracts enforced through bounded views and
  schedule alignment for trusted in-process Python strategies, not a security
  sandbox.
- The frontend dashboard remains a static/offline review UI consuming result
  JSON; live backend orchestration is a separate integration concern.
