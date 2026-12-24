# TradeX AI Research Subsystem

This historical Step 2 design describes the data contracts and initial roles.
Use the [current architecture](final_architecture.md) for implemented roles,
execution order and final review. The root main.py remains a startup check.

## Package map

Under src/tradex_ai, each package has one responsibility.

| Package | Responsibility |
| --- | --- |
| agents | Future implementations of the six research roles |
| prompts | Future versioned instructions for each role |
| schemas | Validate inputs, outputs, findings, hypotheses, synthesis, and proposals |
| providers | Future adapters for model providers |
| orchestration | Coordinate tasks, snapshots, deadlines, and results |
| synthesis | Compare claims, rank hypotheses, and record disagreements |
| api | Receive requests and return validated results |
| storage | Persist snapshots, evidence references, and run records |

At the root, tests contains contract checks. pytest.ini adds src to the test
import path. examples is reserved for examples. docs/schemas contains the
generated JSON Schema contracts.

## Communication and context

The six provisional AgentRole values are MARKET_ANALYST, TECHNICAL_ANALYST,
NEWS_ANALYST, MACRO_ANALYST, STRATEGY_RESEARCHER, and RISK_CRITIC. Confirm
the names with the team before other services depend on them.

1. The orchestrator assigns a run_id for the research request and a task_id
   per assignment. Each AgentTask carries the role, objective, instrument
   scope, timeframe, context_snapshot_id, and timezone-aware time_cutoff.
   The snapshot producer must exclude information unavailable by that cutoff.
2. The orchestrator supplies allowed_tools, a JSON constraints object, and
   output_schema (a contract name such as AgentOutput). Market data and
   technical indicators contain timestamped numeric observations by instrument.
   Macro observations omit the instrument. Events carry headlines, sources,
   and publication times. Portfolio positions map instruments to quantities.
   Omitted or null context means unavailable. An empty list records a supplied
   collection with no entries. No observations are inferred.
3. Roles exchange validated records through the orchestrator. Each AgentOutput
   echoes the run, task, and role and reports PENDING, RUNNING, SUCCESS,
   PARTIAL, FAILED, or TIMEOUT. The orchestrator should check those identifiers
   against the assignment and preserve incomplete results and warnings.
4. Each output includes a summary, findings, evidence references, assumptions,
   uncertainty, confidence, warnings, elapsed milliseconds, and model and prompt
   versions. Each ResearchFinding links a claim to evidence references and
   confidence. References are identifiers resolved against the run's evidence
   store. Confidence is self-reported on [0, 1] and has no probability calibration.

## Synthesis

Collect findings from the four analysis roles. The strategy researcher uses
the shared evidence to formulate StrategyHypothesis records with an ID, title,
description, scope, timeframe, proposed logic, assumptions, evidence references,
and confidence. Proposed logic is descriptive text only.

ResearchSynthesis orders hypotheses best first. Keep supporting and
contradictory findings, unresolved conflicts, the summary, evidence references,
and warnings. Each scoring row names a hypothesis ID, criterion, numeric score,
rationale, and evidence references. Record rejected IDs with reasons. The
orchestrator must check that references resolve. No scoring formula is assumed.
The risk critic reviews the candidate and the proposal records its verdict.

## Proposed v1 handoff

StrategyProposal includes strategy ID, version, name, full hypothesis, scope,
timeframe, entry and exit rule trees, scalar parameters, sizing assumptions,
stop rules, risk controls, evidence references, assumptions, uncertainty,
warnings, and critic verdict.

Each entry or exit is a numeric comparison or an AND/OR group containing
at least two children. Stop conditions use the same grammar. For example,

```json
{
  "operator": "AND",
  "rules": [
    {"feature": "RSI", "operator": "LESS_THAN", "value": 30},
    {"feature": "volume", "operator": "GREATER_THAN", "value": 1000}
  ]
}
```

Feature names are identifiers. Consumers must resolve them against a known
feature registry, reject unsupported names, and map comparison operators to
fixed operations. Never evaluate strings as code. Text fields are descriptive.

The producer serializes a validated proposal with proposal.model_dump_json().
A Python consumer can call StrategyProposal.model_validate_json(payload).
Other subsystems can validate the JSON against
[StrategyProposal.schema.json](schemas/StrategyProposal.schema.json) and check
version compatibility before mapping fields. The schema checks structure.
Evidence resolution, feature availability, and review decisions require
separate checks. **The final contract must be agreed with the backtesting
team** before integration, including version support and feature semantics.

## Maintenance

Run from the project root in PowerShell. The exporter rewrites only the six
generated schema files. Regenerate after changing public models.

```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m tradex_ai.schemas.export
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe main.py
```

