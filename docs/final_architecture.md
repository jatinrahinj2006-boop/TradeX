# TradeX research architecture

The subsystem runs locally for research. It ends at a reviewed JSON proposal.
The root main.py checks startup. examples/run_api.py serves FastAPI.

## Execution path

1. FastAPI validates ResearchRequest, reserves a run ID and creates an
   AgentTask seed. The caller is responsible for snapshot quality, instrument
   selection and excluding information unavailable at the cutoff.
2. ResearchOrchestrator creates five independent tasks using the same run
   ID, scope, snapshot and cutoff. asyncio.gather waits for all five results.
   The collector applies bounded timeouts and transient retries. Failed
   agents remain visible. Successful and partial records feed synthesis.
3. The hypothesis extractor accepts structured candidates or explicitly
   marked Hypothesis findings. Deduplication normalizes logic within scope
   and timeframe. Candidate-free runs skip the critic with a warning.
4. StrategyCriticAgent reviews the available research. Synthesis records
   ranking, explanations, disagreements and justified rejections. The
   [scoring guide](orchestration.md) describes deterministic point weights.
   These scores measure research support only.
5. RunStore retains the seed, original outputs, research verdict and
   synthesis in process memory. Retrieving a run does not trigger inference.
6. The proposal route selects an existing hypothesis. The generator merges
   explicit rules with structured context. Missing conditions or controls
   stop issuance. Generator output alone is never eligible.
7. The final review reuses StrategyCriticAgent. Its task ID ends in
   `:final:<strategy_id>`. The critic receives a private snapshot of every
   proposal field except the verdict, along with findings, supporting and
   contradictory evidence and unresolved conflicts. Stale strategy_details
   are removed. The final task has a 60-second timeout and no retries.
8. The returned proposal retains the reviewed fields and records the final
   verdict in critic_verdict. The original verdict stays in RunResult.critic.
   Only the response carries the final decision. Retain the response for
   audit. Each submission gets a fresh ID and review. There is no durable
   approval token or immutable handoff artifact.

## Six agents

| Agent | Provider | Step 2 role | Responsibility |
|---|---|---|---|
| Hypothesis | NVIDIA | STRATEGY_RESEARCHER | Testable research ideas |
| Market Regime | NVIDIA | MARKET_ANALYST | Regime and uncertainty |
| Signal Discovery | NVIDIA | TECHNICAL_ANALYST | Candidate signals and limitations |
| Risk Research | Groq | MACRO_ANALYST | Exposure, risk observations and proposed controls |
| Event Interpretation | Groq | NEWS_ANALYST | Evidence from untrusted announcements |
| Strategy Critic | Groq | RISK_CRITIC | Initial hypothesis review and independent final condition review |

The registry resolves one assignment per call. Each assignment has separate
credential and model variables. No automatic fallback occurs. Provider
adapters send the specialist prompt and task, validate JSON, verify response
identity and versions, and isolate provider errors. Mock inference produces
partial samples and REVISE for the critic. A normal six-output run followed
by a complete proposal therefore invokes the critic twice.

## Decision boundaries

Original rejection blocks generation. A final REJECT returns REJECTED.
REVISE returns DRAFT. Missing, failed, timed-out, mismatched or incomplete
approval yields NEEDS_INPUT. A final approval requires a successful cited
review. Prior revision, partial original review, ambiguous batch review or
scope mismatch still block eligibility. The API exposes no caller-supplied
approval switch. See the [proposal contract](strategy_proposal.md) and
[handoff checklist](deployment_and_handoff.md).
