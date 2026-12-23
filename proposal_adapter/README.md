# TradeX StrategyProposal v1 → Backtesting Adapter

Standalone, deterministic adapter translating a verified `StrategyProposal v1` JSON handoff into the existing immutable `SignalSeries` contract (`backtesting.strategy.signal_plan`) and providing an event-driven `ProposalRuleStrategy` compatible with `backtesting.engine.run_backtest`.

Member 2's full READY `Readiness` envelope can be converted through `TrustedProposalHandoff.from_ready_envelope(envelope, source_system=..., exported_by=..., exported_at=..., readiness_reference=...)`. Raw proposal JSON or a bare proposal mapping remains rejected because it does not carry verified READY provenance.

It has **zero dependency** on FastAPI, Pydantic, or AI orchestration packages, and does not modify order management, execution simulation, portfolio accounting, cost calculation, or performance metrics.

## Architecture & Module Responsibilities

| Module | Responsibility |
| --- | --- |
| `proposal_adapter/exceptions.py` | Structured exception hierarchy subclassing `BacktestError`. |
| `proposal_adapter/provenance.py` | `TrustedProposalHandoff` — enforces explicit `READY` readiness/export provenance. Standalone JSON is never treated as proof of eligibility. |
| `proposal_adapter/features.py` | Explicit `FeatureRegistry` supporting `RSI` (`RSI_WILDER` via `research.indicators.rsi`) and `RET` (`SIMPLE_RETURN` `close[i] / close[i-1] - 1`). |
| `proposal_adapter/rules.py` | Static rule compiler & evaluator supporting `LESS_THAN`, `LESS_THAN_OR_EQUAL`, `GREATER_THAN`, `GREATER_THAN_OR_EQUAL`, `EQUAL`, `NOT_EQUAL`, and recursive `AND`/`OR` groups. Never uses `eval` or `exec`. |
| `proposal_adapter/sizing.py` | Explicit caller-supplied `FixedQuantitySizing(quantity)`. Proposal text (`position_sizing_assumptions`, `risk_controls`) is descriptive only and never parsed. |
| `proposal_adapter/validator.py` | Independent `v1` schema and semantic validator returning immutable `ValidatedStrategyProposal`. |
| `proposal_adapter/adapter.py` | `compile_proposal_to_signal_series(...) -> SignalSeries`, `ProposalRuleStrategy`, and `load_proposal_json(...)`. |

## Supported v1 Contract & Feature Registry

Only `proposal_version == "v1"` is accepted. All required fields, types, numeric finiteness, feature metadata, and rule trees are validated upfront. `timeframe` must be a positive compact duration such as `15m`, `4h`, `1d`, or `1w`; when the dataset timestamp spacing can be inferred, the adapter also requires it to match the proposal timeframe.

| Feature ID | Indicator | Source | Lookback | Unit | Warm-up |
| --- | --- | --- | --- | --- | --- |
| `RSI` | `RSI_WILDER` | `close` | Positive integer (canonical: `14`) | `points_0_100` | Indices `< lookback` are `NaN` |
| `RET` | `SIMPLE_RETURN` | `close` | `1` (exact) | `fraction` | Index `0` is `NaN` |

Missing metadata, unsupported indicators, unsupported sources, wrong units, non-integral/non-positive lookbacks, duplicate/conflicting definitions, unknown feature IDs, and non-finite inputs are rejected.

## Evaluation Semantics & Warm-Up Policy

- **Level-triggered:** Rules evaluate after each completed bar against that bar's feature values. No implicit crossover detection.
- **Same-bar evaluation:** All clauses inside nested `AND`/`OR` groups read the same completed bar's values.
- **Warm-up policy:** `NaN` feature values during warm-up never trigger conditions (always evaluate to `False`).
- **Position transitions:**
  - Flat + entry true → `BUY` (using caller-supplied `FixedQuantitySizing`)
  - Long + stop true → `SELL` (**stop takes precedence over normal exit**)
  - Long + exit true → `SELL`
  - Otherwise → `HOLD`
- **No pyramiding and no same-bar re-entry.**
- **Stop semantics:** `RET <= -0.03` is a close-detected one-bar close-to-close return stop. It is independent of entry price and does **not** provide intraday protection or guarantee execution at the threshold.
- **Execution timing:** Signals emitted at bar close `i` are eligible for execution no earlier than bar `i + 1` open (enforced by the existing engine/OMS).
- **Provenance:** Both adapter modes record the validated proposal fields (including descriptive fields such as parameters, hypothesis, evidence refs, assumptions, uncertainty, and warnings), trusted handoff metadata, sizing configuration, and signal semantics in immutable parameter provenance.

## Execution-State Safeguard: Scheduled Replay vs. Event-Driven Adapter

`ScheduledSignalStrategy` sets an internal `_long_intent = True` flag when emitting a `BUY` before knowing whether the order will fill at bar `i + 1` open. If the order is **rejected** (for example, insufficient cash), `ScheduledSignalStrategy` remains blocked from emitting subsequent `BUY` signals until a scheduled `SELL` resets `_long_intent`.

- Use **`compile_proposal_to_signal_series`** + `ScheduledSignalStrategy` when you need an immutable, precomputed `SignalSeries` artifact with full provenance and exact dataset alignment.
- Use **`ProposalRuleStrategy`** when you need authoritative evaluation against actual `StrategyContext.position_quantity` so rejected orders never cause stale position-state drift.

## Example Usage

```python
from datetime import datetime, timezone
from backtesting import BacktestConfig, run_backtest
from backtesting.data.validator import validate_market_data
from backtesting.strategy import ScheduledSignalStrategy
from proposal_adapter import (
    FixedQuantitySizing,
    ProposalRuleStrategy,
    TrustedProposalHandoff,
    compile_proposal_to_signal_series,
    load_proposal_json,
)

raw = load_proposal_json("examples/strategy_proposal_v1.json")
handoff = TrustedProposalHandoff(
    proposal=raw,
    readiness_status="READY",
    source_system="tradex_ai",
    exported_by="release_gate",
    exported_at=datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc),
    is_trusted=True,
)
validated = validate_market_data(df, "DEMO")
sizing = FixedQuantitySizing(1.0)

# Option 1: Immutable SignalSeries → ScheduledSignalStrategy
series = compile_proposal_to_signal_series(handoff, validated, sizing)
result_scheduled = run_backtest(
    df, ScheduledSignalStrategy(series, validate_against=validated), BacktestConfig(initial_capital=10_000.0), symbol="DEMO"
)

# Option 2: Authoritative event-driven actual-position-state evaluation
result_event = run_backtest(
    df, ProposalRuleStrategy(handoff, sizing), BacktestConfig(initial_capital=10_000.0), symbol="DEMO"
)
```

## Known Limitations

- Only `proposal_version == "v1"` is supported.
- Only `RSI` (`RSI_WILDER`) and `RET` (`SIMPLE_RETURN`, lookback `1`) are registered.
- Only `FixedQuantitySizing` is implemented for explicit sizing.
- `position_sizing_assumptions` and `risk_controls` text fields are recorded as descriptive provenance only; they are never parsed or enforced.
- No intraday stops, pyramiding, short selling, or dynamic code execution.
- `compile_proposal_to_signal_series` assumes scheduled intents fill; use `ProposalRuleStrategy` when order rejections are possible.
