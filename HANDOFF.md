# TradeX Handoff

This document is a complete starting point for a new agent/developer with no
prior context. Read it before changing anything.

## 1. What this repository/workspace is

TradeX is a multi-member project. This working tree is on the **`backtesting-ui`**
branch and contains the completed backtesting, research, dashboard, and
`StrategyProposal v1` adapter work. It does **not** contain Member 2's full AI
agent application, which lives on the separate **`origin/ai-agents`** branch.

### Current Git state (at handoff time)

- Branch: `backtesting-ui`
- HEAD: `1e7e12e Add final remediation and hybrid research report`
- Remote tracking branch: `origin/backtesting-ui` at the same commit; branch is
  **0 commits ahead / 0 behind** at this snapshot.
- Recent committed history:
  - `1e7e12e` final remediation and hybrid research report
  - `b40c1c7` hybrid parity tests and reproducible research sweep
  - `dbd445e` vectorized research package and scheduled signal replay
  - `6a8a976` accounting reconciliation, mutation, and defect regression tests
  - `174d646` P2 provenance, validation, and frontend contract fixes
  - `53a3005` P1 correctness fixes and regression tests
  - `481c67f` backtesting review dashboard
  - `879bbd1` reproducible example and integration docs

### Important uncommitted/untracked state

The latest adapter integration and some UI/docs work are **uncommitted/untracked**.
A fresh `git clone` of `backtesting-ui` alone will **not** contain them. Transfer
the working tree (including untracked files) or commit/push only if explicitly
instructed; do not assume permission to commit or push.

Modified tracked files (pre-existing/unrelated to adapter work unless noted):

- `README.md`
- `frontend/backtesting/app.js`
- `frontend/backtesting/index.html`
- `frontend/backtesting/styles.css`

Untracked files/directories to preserve:

- `.gitignore`
- `assets/` (logos/wordmarks)
- `examples/strategy_proposal_v1.json`
- `frontend/backtesting/fonts/`
- `frontend/backtesting/tabs.js`
- `frontend/backtesting/tradex-logo.png`
- `proposal_adapter/` (the StrategyProposal v1 adapter)
- `tests/proposal_adapter/` (adapter + Member 2 compatibility tests)

This handoff also adds:

- `HANDOFF.md`
- `requirements.txt`

Do not overwrite or discard pre-existing uncommitted work. Do not modify
`frontend/` or existing execution/accounting logic unless the user explicitly asks.
Do not modify `origin/ai-agents` or commit/push without explicit instruction.

## 2. System architecture and authority boundaries

The authoritative path is the deterministic, event-driven `BacktestEngine`:

- **`backtesting/`** — event-driven engine, data validation, order management,
  execution simulator, portfolio accounting, performance metrics, immutable
  `SignalPlan`/`SignalSeries`, `ScheduledSignalStrategy`, and `BacktestResult`.
- **`research/`** — vectorized indicators/signals, sweeps, and ranking. Research
  is pre-trade analysis only; it must not become an independent accounting or
  execution authority.
- **`proposal_adapter/`** — translates a trusted `StrategyProposal v1` handoff
  into either an immutable `SignalSeries` or an event-driven `ProposalRuleStrategy`.
- **`frontend/backtesting/`** — review dashboard consuming `BacktestResult.to_dict()`.
  Keep accounting/metrics authoritative in the engine; do not compute performance
  numbers in the UI.
- **`examples/`** — reproducible examples and canonical proposal fixture.

Core invariants:

- `BacktestEngine` is the sole authority for orders, executions, trades, costs,
  equity curves, and metrics.
- A signal produced after bar `i` close is eligible for execution **no earlier
  than bar `i + 1` open**. `eligible_bar_index = signal_bar_index + 1`.
- Engine runs are deterministic; identical inputs/config produce identical
  serialized results and default `run_id`.
- No look-ahead: strategies receive bounded views of data through the current bar.
- Long-only, single-instrument, full-fill, next-open market orders. Explicit
  limitations are documented in `backtesting/README.md` and
  `backtesting/STAGE6_FINAL_REPORT.md`.

## 3. Proposal adapter (`proposal_adapter/`)

See `proposal_adapter/README.md` for the detailed contract. Key modules:

| Module | Purpose |
| --- | --- |
| `provenance.py` | `TrustedProposalHandoff`, `verify_handoff`, and `TrustedProposalHandoff.from_ready_envelope()` |
| `validator.py` | Strict `v1` schema/semantic validation, timeframe parsing/alignment, provenance serialization |
| `features.py` | Causal `FeatureRegistry`: `RSI` (`RSI_WILDER`) and `RET` (`SIMPLE_RETURN`, lookback `1`) |
| `rules.py` | Static recursive `AND`/`OR` + six comparison operators; no `eval`/`exec` |
| `sizing.py` | Explicit caller-supplied `FixedQuantitySizing` |
| `adapter.py` | `compile_proposal_to_signal_series`, `ProposalRuleStrategy`, `load_proposal_json` |
| `exceptions.py` | Structured exceptions inheriting `BacktestError` |

### Trusted handoff rules

- Raw `StrategyProposal v1` JSON, a parsed raw proposal `dict`, or Member 2's
  `ready_json()` output **must not** be treated as proof of READY approval.
  They are rejected by the adapter.
- Use a `TrustedProposalHandoff` from a trusted review/export boundary.
- `TrustedProposalHandoff` is immutable and requires:
  - proposal mapping
  - `readiness_status == "READY"` (case-insensitive normalized)
  - `is_trusted is True`
  - non-empty `source_system` and `exported_by`
  - timezone-aware `exported_at`
  - optional non-empty `readiness_reference`
- `TrustedProposalHandoff.from_ready_envelope(envelope, ...)` accepts Member 2's
  full `Readiness` envelope mapping and strictly requires:
  - `status == "READY"`
  - `eligible_for_backtesting is True` (exactly boolean `True`, not `1`/`"true"`)
  - `critic_verdict == "APPROVE"`
  - `reasons == []` (actual empty list)
  - `missing == []` (actual empty list)
  - `proposal` is a mapping
  - `proposal["critic_verdict"] == "APPROVE"`
- The bridge does not cryptographically authenticate approval; callers must
  obtain the envelope from a trusted review boundary. Do not weaken this.
- If Member 2 passes a Pydantic object, convert it first with
  `model_dump(mode="json")`; do not add Pydantic to this project.

### Supported v1 semantics

- Only `proposal_version == "v1"`.
- Timeframes must be parseable durations (e.g. `15m`, `4h`, `1d`, `1w`; aliases
  like `daily` accepted). When dataset spacing can be inferred, it must match.
- Registered features only:
  - `RSI`: `RSI_WILDER`, source `close`, positive integer lookback (canonical 14), unit `points_0_100`; warm-up indices `< lookback` are `NaN`.
  - `RET`: `SIMPLE_RETURN`, source `close`, lookback exactly `1`, unit `fraction`; index 0 is `NaN`.
- Warm-up `NaN` never triggers rules.
- Level-triggered evaluation after each closed bar; no crossover inference.
- Stop conditions take precedence over normal exit.
- No pyramiding and no same-bar re-entry.
- Sizing is explicit engine-side `FixedQuantitySizing`; prose fields
  `position_sizing_assumptions` and `risk_controls` are provenance only.
- Provenance preserves proposal descriptive fields, handoff metadata, sizing,
  and signal semantics immutably.

### Two execution modes

1. **`compile_proposal_to_signal_series(...)` + `ScheduledSignalStrategy`**
   — produces an immutable, dataset-aligned `SignalSeries` artifact with
   provenance. Good for precomputed replay and research integration. Note:
   `ScheduledSignalStrategy` sets `_long_intent` before knowing whether the next
   open order fills; after a rejected entry it stays blocked until a scheduled
   SELL resets intent.
2. **`ProposalRuleStrategy(...)`** — event-driven evaluation using authoritative
   `context.position_quantity`; avoids stale position-state drift after rejected
   orders. Prefer this when order rejections are possible.

## 4. Member 2 (`origin/ai-agents`) handoff compatibility

Member 2's latest branch tip at audit time: `7f594ee` (`Publish canonical v1
READY fixtures and API-independent proposal export`).

Relevant files on `origin/ai-agents`:

- `src/tradex_ai/proposals/__init__.py`
- `docs/proposal_ready.json`
- `examples/strategy_proposal_v1.json`
- `docs/deployment_and_handoff.md`
- `tests/test_handoff.py`

Key findings:

- Member 2's `ready_json(result)` re-validates a READY `Readiness` result and then
  exports **only the nested `StrategyProposal` JSON string**. It strips the
  readiness envelope and has no trusted export metadata.
- Therefore `ready_json()` output is proposal-compatible but cannot be passed
  directly as a handoff; the adapter correctly rejects it as untrusted.
- Member 2's API/review flow and `docs/proposal_ready.json` use the full
  `Readiness` envelope. Our bridge consumes that envelope and attaches explicit
  trusted metadata.
- Canonical proposal fields, operators, rule groups, identifiers, hypothesis,
  evidence/assumptions/uncertainty/warnings, and registered RSI/RET metadata are
  compatible.
- Member 2's standalone fixture has float lookbacks (`14.0`, `1.0`) while
  `docs/proposal_ready.json` has ints (`14`, `1`); both are accepted and
  `ready_json` output is value-equal to the canonical fixture.
- Local `examples/strategy_proposal_v1.json` and
  `tests/proposal_adapter/fixtures/strategy_proposal_v1.json` match
  `origin/ai-agents:examples/strategy_proposal_v1.json` byte-for-byte
  (SHA-256 `63fdf1c1da3f6a51221367a3c32ab22715a08d7e4ee353a438884fd6dab8e53d`).
- The compatibility test `tests/proposal_adapter/test_member2_handoff_compat.py`
  runs both `ScheduledSignalStrategy` and `ProposalRuleStrategy` against the
  canonical READY envelope fixture and verifies identical orders/executions/trades/
  equity and next-bar eligibility. On the 36-bar synthetic `DEMO` dataset it
  produces final equity `10020.0`, 4 orders, 3 executions, 1 trade, with expected
  expiry/open-position warnings.

Bridge usage example:

```python
import json
from datetime import datetime, timezone

from proposal_adapter import TrustedProposalHandoff

with open("docs/proposal_ready.json", encoding="utf-8") as handle:
    envelope = json.load(handle)

handoff = TrustedProposalHandoff.from_ready_envelope(
    envelope,
    source_system="tradex_ai",
    exported_by="review_proposal",
    exported_at=datetime.now(timezone.utc),
    readiness_reference=envelope["proposal"]["strategy_id"],
)
```

## 5. Environment setup on a new machine

Requires:

- Python **3.12+** recommended (tested on Python 3.13.15; `requirements.txt`
  pins `numpy==2.5.5`, which requires Python >=3.12).
- Git with the repository's `origin/ai-agents` remote ref available for the
  cross-branch compatibility test. If missing, run `git fetch origin ai-agents`
  (or `git fetch --all`) from a network-enabled clone.
- Node.js (tested with v24.22.1) for frontend behavior tests. If Node is absent,
  those tests are skipped by `pytest.mark.skipif`.
- No Pydantic/FastAPI dependency is needed for this branch.

Linux/macOS:

```bash
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Windows PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

If transferring from the previous machine, remember to bring the uncommitted
and untracked files listed in Section 1. If using a fresh clone, ensure
`origin/ai-agents` exists (the fixture compatibility test reads it via
`git show origin/ai-agents:...`).

## 6. Test commands and expected results

Run from the repository root.

Adapter + cross-branch compatibility tests:

```bash
PYTHONDONTWRITEBYTECODE=1 python -B -m pytest tests/proposal_adapter -q -p no:cacheprovider
```

Expected: **41 passed** (36 adapter tests + 5 Member 2 compatibility tests).

Existing backtesting + frontend suites:

```bash
PYTHONDONTWRITEBYTECODE=1 python -B -m pytest tests/backtesting tests/frontend -q -p no:cacheprovider
```

Expected: **220 passed** when Node is installed. Frontend behavior tests may skip
if Node is unavailable.

Complete regression suite:

```bash
PYTHONDONTWRITEBYTECODE=1 python -B -m pytest tests/proposal_adapter tests/backtesting tests/frontend -q -p no:cacheprovider
```

Expected at handoff completion: **261 passed** in ~0.6s (last local run:
`261 passed in 0.56s`; compatibility file alone: `5 passed in 0.17s`).

Optional canonical fixture identity check:

```bash
cmp -s <(git show origin/ai-agents:examples/strategy_proposal_v1.json) examples/strategy_proposal_v1.json
```

Expected exit status `0`.

Do **not** run `frontend/backtesting/export_sample.py` casually: it writes
`frontend/backtesting/sample-result.js`.

## 7. Known limitations and residual issues

Engine/hybrid limitations (intentional/current scope):

- Long-only, single-instrument, full-fill, next-open market orders only.
- No shorting, pyramiding, partial fills, limit/stop orders, intrabar paths,
  active cancellations, market impact, borrow/funding, corporate actions, or taxes.
- Gap detection cannot infer normal spacing with too few bars.
- `compile_proposal_to_signal_series` assumes scheduled intents fill; rejected
  entries can leave `ScheduledSignalStrategy` stale until a scheduled SELL. Use
  `ProposalRuleStrategy` for authoritative actual-position behavior.

Adapter compatibility limitations:

- Bridge validates envelope fields but is not a cryptographic signature; receive
  envelopes from a trusted boundary.
- Member 2's `ready_json()` still exports only the nested proposal; retain/transfer
  the full `Readiness` envelope for the bridge.
- Member 2's schema is broader: adapter deliberately rejects unsupported features
  and non-canonical/unparseable timeframe text, and requires dataset timeframe
  alignment.
- Sizing prose remains descriptive; callers supply `FixedQuantitySizing`.

Known pre-existing frontend/replay observations (not changed by adapter work):

- `frontend/backtesting/app.js` accepts `eligible_bar_index == signal_bar_index`
  (its check only rejects `<`), even though the engine rule is `signal + 1`.
- Precomputed `SignalSeries` replay can emit an extra rejected SELL/warning after
  a rejected entry, while final equity remains equal to event-driven mode.

## 8. Where to read more

- `backtesting/README.md` — engine API, input/config contracts, semantics, testing, limitations.
- `backtesting/STAGE6_FINAL_REPORT.md` — remediation + hybrid architecture report, commits, integration notes.
- `backtesting/DEFECT_TEST_MAPPING.md` — defect-to-regression-test map.
- `research/README.md` — vectorized indicators/signals/sweeps/ranking and authority boundary.
- `proposal_adapter/README.md` — adapter contract, feature registry, semantics, two execution modes.
- `examples/strategy_proposal_v1.json` — canonical proposal fixture (matches Member 2).
- `examples/backtesting/run_sma_crossover.py` — reproducible engine example.
- `examples/research/run_sma_sweep.py` — reproducible research/hybrid example.
- `tests/proposal_adapter/test_member2_handoff_compat.py` — Member 2 READY envelope bridge coverage.

## 9. Suggested first actions for the next agent

1. Confirm working-tree state and preserve all uncommitted/untracked files:
   `git status --short --branch`.
2. Create the virtual environment and install `requirements.txt`; ensure
   `origin/ai-agents` and Node are available for the full suite.
3. Run the complete regression command in Section 6 and confirm 261 passed.
4. Read `proposal_adapter/README.md`, `backtesting/README.md`, and this file
   before changing behavior.
5. Only make changes on explicit request; do not commit/push, touch frontend,
   weaken READY provenance, introduce Pydantic into this branch, or modify
   Member 2's branch unless asked.
