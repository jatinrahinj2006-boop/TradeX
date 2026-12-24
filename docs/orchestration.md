# Step 5 research pipeline

From the project root in PowerShell, run the offline demo and tests.

```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe examples\run_research_pipeline.py
.\.venv\Scripts\python.exe -m pytest tests/test_orchestration.py -v
.\.venv\Scripts\python.exe -m pytest -q
```

The demo supplies a synthetic candidate and two synthetic observations in the
seed. All six agents use Step 3 mock responses. They report PARTIAL, so the
summary says Incomplete even though all six returned. No credentials are required.

## Calling the orchestrator

In an async caller with a validated AgentTask named seed, use

```python
from tradex_ai.orchestration import ResearchOrchestrator

pipeline = ResearchOrchestrator(
    mock=True, timeout=60, timeouts={"RISK_RESEARCH": 30},
    retries=1, weights={"conflict": 30},
)
synthesis = await pipeline.run(seed)
print(synthesis.model_dump_json(indent=2))
```

Use a separate instance for each active run. The latest original AgentOutput
records, including the critic verdict, are available in pipeline.outputs by
task ID. Retain the seed and these records for source-level review. Explicit
mock=False can incur provider charges. The registry selects each provider
and credential independently. There is no failover.

## Two execution stages

1. Hypothesis, Market Regime, Signal Discovery, Risk Research and Event
   Interpretation use the same snapshot without dependencies on each other.
   asyncio.gather lets their requests overlap while collecting in fixed order.
   The builder deep-copies the seed, assigns the registered role and appends
   the agent name to the seed task ID. The run ID, scope, timeframe, cutoff
   and snapshot stay unchanged. The caller supplies data filtered to the cutoff.
2. After collection the Strategy Critic receives all SUCCESS and PARTIAL
   outputs, findings, risk observations, conflicts, candidates and limitations
   in constraints. Missing candidates skip the critic with a warning. No
   verdict is inferred. Every non-success status or skipped critique makes
   the run incomplete.

The seed must use output_schema AgentOutput. Optional candidate_hypotheses
and research_findings in constraints must match the Step 2 contracts.
Malformed seed records fail input validation. A Hypothesis Agent finding
starting with `Hypothesis:` supplies new proposed logic. Its full claim,
assumptions, confidence and finding references are retained. Its ID is the
task ID plus the one-based finding position. Ordinary observations cannot
create candidates.

Each attempt has its own timeout in seconds. An override uses the uppercase
Step 3 agent name. The default permits one retry, configurable from zero to
five. Only timeout, rate limit and temporary unavailability qualify. Delays
start at 0.1 seconds and double. Retries reuse the same task identity.
Authentication, bad model and parsing errors stop immediately. Exceptions
become sanitized failures. Failed outputs remain in pipeline.outputs, and
the critic receives their limitations. Partial findings stay eligible.

## Evidence and disagreements

Duplicate detection compares sorted instrument scope, exact timeframe and
proposed logic after case, whitespace and final-period normalization.
Titles alone never trigger a merge. Keep the first ID, combine distinct
references and assumptions, and take the lower confidence. Warnings map
duplicate IDs to the retained ID. Original records remain in the seed or
agent outputs. Paraphrases can remain separate.

The task asks agents to label findings with `Support:` or `Contradiction:`.
The conflict resolver also recognizes selected negative phrases such as
unsuitable conditions, insufficient evidence and significant risk. Conflicts
include source task IDs. Unclassified observations are retained in the raw
outputs and sent to the critic without assigning them a stance. These text
rules can miss implicit contradictions or misread negation. Review source
claims before relying on a classification.

REVISE and REJECT remain unresolved objections. Only a successful REJECT
for one distinct candidate moves it to rejected_candidates. A batch verdict
does not identify an individual rejected candidate. It produces a warning
and retains the candidates for review. The critic never overrides evidence.

## Deterministic research support score

Weights are configurable by name. All weights are in [0, 100], with positive
references and support weights. Default point contributions are

| Criterion | Calculation |
|---|---|
| confidence | 20 times model-reported confidence when cited, otherwise zero |
| references | 40 times the number of distinct candidate references capped at two, divided by two |
| support | 40 if any supporting finding shares a candidate reference, otherwise zero |
| conflict | Subtract 25 if any contradictory finding exists in this run |
| assumptions | Subtract 10 times the distinct assumption count capped at three, divided by three |

Rows report nonnegative magnitudes rounded to six decimals. Add the first
three, subtract the last two, and clip to [0, 100]. The total row records
the result. Rank descending, breaking ties by hypothesis ID. No citations
means zero support points and an explicit warning. A shared snapshot is a
coarse link. Conflict penalties apply across the run because findings lack
candidate IDs. Risk observations and uncertainty are forwarded for review.
The critic verdict is a review decision outside the arithmetic.

The score measures research support only. Reference counts do not establish
evidence quality. Model confidence has no probability calibration. Neither
value predicts profitability or trading success.
