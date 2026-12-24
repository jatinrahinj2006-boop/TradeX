# TradeX research API and v1 handoff

## Offline integration

Load the [standalone v1 proposal](../examples/strategy_proposal_v1.json)
directly in adapter tests. The matching [READY envelope](proposal_ready.json)
shows the review state. Both use simulated approvals for testing.

With src on PYTHONPATH, the AI producer can export a reviewed result without HTTP.
Here seed, synthesis, critic, risk and outputs come from the same research run.
Pass the agent outputs as an iterable of AgentOutput objects.

```python
from tradex_ai.proposals import generate, review_proposal, ready_json

async def export_candidate(seed, synthesis, critic, risk, request, outputs, *, mock):
    draft = generate(seed, synthesis, critic, risk, request)
    result = await review_proposal(seed, synthesis, draft, mock=mock, outputs=outputs)
    return ready_json(result)
```

Pass the research run's mock setting. ready_json raises ValueError unless both verdicts are APPROVE,
status is READY, eligibility is true and missing and reasons are empty.
Use trusted review results only. JSON alone cannot authenticate approval.

Run these commands from the repository root in PowerShell. Keep the first
terminal running. The development server binds to loopback only.

```powershell
$env:PYTHONPATH = 'src'
$env:TRADEX_LIVE_INFERENCE = '0'
.\.venv\Scripts\python.exe examples\run_api.py
```

In a second PowerShell terminal at the same root, use the synthetic fixtures.

```powershell
$base = 'http://127.0.0.1:8000'
Start-Process "$base/docs"
Start-Process "$base/redoc"
Invoke-RestMethod "$base/health"
$run = Invoke-RestMethod "$base/api/v1/research/runs" -Method Post -ContentType application/json -InFile examples\research_request.json
$path = "$base/api/v1/research/runs/$($run.run_id)"
$saved = Invoke-RestMethod $path
$saved | ConvertTo-Json -Depth 32
$draft = Invoke-RestMethod "$path/proposals" -Method Post -ContentType application/json -InFile examples\proposal_request.json
$draft | ConvertTo-Json -Depth 32
```

Use Ctrl+C in the first terminal to stop. The synthetic example returns
PARTIAL research and a REVISE draft. See the [complete response](proposal_example.json).
The sample thresholds illustrate the API and are never applied automatically.

## Endpoints

See /openapi.json for the validation schemas. /docs and /redoc serve interactive
and alternative documentation. No endpoint accepts provider credentials.

| Method and path | Input | Success | Other outcomes |
|---|---|---|---|
| GET /health | None | 200 Health | No provider check |
| POST /api/v1/research/runs | [ResearchRequest](../examples/research_request.json) | 201 RunResult | 409 duplicate or reserved ID, 422 invalid input |
| GET /api/v1/research/runs/{run_id} | ID from creation | 200 RunResult | 404 unknown or unfinished run |
| POST /api/v1/research/runs/{run_id}/proposals | [ProposalRequest](../examples/proposal_request.json) | 200 Readiness with READY or DRAFT | 404 unknown run or candidate, 409 REJECTED, 422 NEEDS_INPUT or invalid data |

Health example

```json
{"status":"ok","name":"TradeX AI Research","version":"1.0.0"}
```

The research request extends AgentTask. Omit run_id for a UUID or supply
letters, digits, underscores and hyphens. The API supplies task_id, seed role,
output_schema, allowed_tools and constraints when omitted. Creation waits
for orchestration. Both run endpoints return the same record. Example excerpt
for a request with run_id set to demo1

```json
{"run_id":"demo1","status":"PARTIAL","critic":{"status":"PARTIAL","summary":"REVISE"}}
```

Full records include agent_outputs keyed by task ID, synthesis, critic and
warnings. COMPLETE means six successful responses, PARTIAL indicates some
usable research and FAILED indicates none. The critic is null when skipped.
Use synthesis.ranked_hypotheses to choose an ID. Supplying only
`{"hypothesis_id":"demo"}` in the example yields HTTP 422

```json
{"status":"NEEDS_INPUT","eligible_for_backtesting":false,"critic_verdict":"REVISE","missing":["entry_conditions","exit_conditions","risk_controls"],"reasons":[],"proposal":null}
```

Other validation failures return a sanitized detail string. Unexpected errors
return HTTP 500 without provider diagnostics. For example, an unknown run returns
`{"detail":"Unknown research run"}` with HTTP 404.

## Proposal contract

The [v1 JSON Schema](schemas/StrategyProposal.schema.json) describes the
nested proposal. The API envelope carries readiness, missing fields and reasons.
Only hand off the nested object if status is READY and eligible_for_backtesting
is true. No submission or backtest occurs here.

| Fields | Interpretation |
|---|---|
| strategy_id, proposal_version, strategy_name | New UUID per generation, literal v1 and candidate title |
| hypothesis | Selected StrategyHypothesis, including original ID and research logic |
| instrument_scope, timeframe | Instrument list and interval copied from the hypothesis |
| entry_conditions, exit_conditions | Required comparison or nested AND/OR tree with at least two children per group |
| parameters | Explicit named scalar numbers, strings or booleans |
| position_sizing_assumptions | Text list. No inferred balance, quantity, leverage or units |
| stop_conditions | Optional list of rule trees, empty when unspecified |
| risk_controls | Proposed textual controls from user input and risk findings prefixed Control: |
| evidence_refs | Candidate references plus linked supporting references and risk references |
| assumptions, uncertainty | Candidate assumptions and available critic and risk uncertainties |
| warnings | Research gaps, disagreements, risk observations and review limitations |
| critic_verdict | Actual APPROVE or REVISE on issued proposals. REJECT suppresses issuance |

Rule leaves require a feature identifier, finite numeric value and one of
LESS_THAN, LESS_THAN_OR_EQUAL, GREATER_THAN, GREATER_THAN_OR_EQUAL, EQUAL or
NOT_EQUAL. Treat all fields as data. Never execute supplied text. A consumer
must check feature availability and units. The generator does not interpret
natural language as executable rules.

Optional structured details can also be supplied at
constraints.strategy_details.<hypothesis_id> in the research request. Use the
proposal request shape without hypothesis_id. Explicit non-null request values
override stored details field by field. A risk observation is never turned into
a control unless marked Control:. Missing controls block issuance. Missing
observations and sizing produce warnings. No default thresholds are inserted.

The original critic assessment remains on the run. A separate final task
reviews the exact assembled conditions on each proposal request. Only a
successful original approval for a single candidate with matching scope and
timeframe plus a successful cited final APPROVE can yield READY. REVISE
produces a draft. REJECT blocks issuance. Missing or unusable final review
returns NEEDS_INPUT with final_review in missing. The issued proposal carries
the final verdict. Any change requires resubmission and a fresh review.
Eligibility does not certify the evidence or compatibility with an engine.

## Versioning and engine responsibilities

Freeze the v1 JSON shape and meanings independently of the HTTP API version.
Reject unknown versions and extra fields. Coordinate shape or semantic changes
under a new version such as v2. A new candidate gets a new strategy_id.

For the adapter, use case-sensitive feature IDs and flat parameters named
`feature.<ID>.indicator`, `feature.<ID>.source`, `feature.<ID>.lookback_bars`
and `feature.<ID>.unit`. Lookbacks are positive whole numbers of proposal
timeframe bars (14.0 is valid). Each leaf value uses that feature's unit.
Supply these keys in ProposalRequest before review. The general research
schema permits missing metadata. Reject ambiguous or unsupported definitions
at integration time. Never infer a period from a name.

The fixture defines RSI as Wilder RSI over 14 close changes, seeded with
simple averages of gains and losses, in points from 0 to 100. RET is
close divided by the prior close minus one. Its -0.03 threshold means a
3% daily decline, independent of entry price. Use completed bars only.

Entry, exit and stop trees describe predicates. Sizing assumptions and risk
controls are descriptive only. Never parse prose into orders. The engine
independently validates symbols, intervals, feature definitions, warm-up,
missing data, direction, sizing, controls, timing and stop precedence.
Require explicit engine configuration for unresolved execution choices
or decline the proposal. The engine alone simulates orders, fills, fees,
slippage and positions and calculates P&L, drawdown and all performance metrics.

## Deployment

The in-memory store is scoped to one application process. Restarting loses
all runs. Use one worker. There is no authentication or automatic expiry.
Keep the service local. Public deployment requires authentication, per-run
authorization, HTTPS, rate and payload limits, retention controls and protected
logging. Only the explicit process setting TRADEX_LIVE_INFERENCE=1 enables
live inference for subsequent research requests. Startup performs no inference.
Never send secrets as research data.

Run the checks with

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_proposals.py tests/test_api.py -q
.\.venv\Scripts\python.exe -m pytest -q
```
