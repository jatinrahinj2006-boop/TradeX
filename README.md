# TradeX – Multi-Agent Research Loop for Adaptive Trading

## AI Research Subsystem

TradeX runs five research roles concurrently, critiques their hypotheses and
scores the evidence. A second call to the same critic reviews each assembled
proposal before eligibility is decided. The local service has no trading or
backtesting engine. Start in offline mode. Python 3.11+ is required for
StrEnum and the Windows checks used Python 3.14.

### Project map

- `src/tradex_ai/agents`, `prompts`, `providers` and `schemas` define the specialists and contracts.
- `orchestration` and `synthesis` collect research, conflicts and scores.
- `proposals`, `api` and `storage` handle final review, HTTP and process-local records.
- `examples`, `tests` and `docs` contain runnable samples, checks and handoff material.

See [current architecture](docs/final_architecture.md),
[validation results](docs/testing_and_validation.md) and
[deployment and handoff](docs/deployment_and_handoff.md).

Step 1 provides a startup check. It prints a confirmation and exits.
Step 2 defines the [research contracts](docs/architecture.md). Step 3 adds
async provider adapters, offline samples and six prompts. The startup check
continues to work without credentials.

### First setup in Windows Command Prompt

Run these commands from the project root with Python installed.

```bat
python -m venv .venv
.venv\Scripts\activate.bat
python -m pip install -r requirements.txt
python main.py
```

### Run again in Command Prompt

```bat
.venv\Scripts\activate.bat
python main.py
```

If PowerShell blocks activation scripts, use the environment's Python directly.

```powershell
.\.venv\Scripts\python.exe main.py
```

Expected output

```text
TradeX AI Research Subsystem Started Successfully!
```

## Step 3 provider configuration

Groq and NVIDIA Build give the research roles independent model choices across
two model catalogs. Each assignment uses its own credential and model setting.
There is no automatic failover. The Groq SDK targets
https://api.groq.com/openai/v1 and the OpenAI SDK targets
https://integrate.api.nvidia.com/v1. Only model and messages are sent as
completion parameters. Choose chat models that can return plain JSON.

From the project root in PowerShell, install the dependencies and create a
local file only if absent.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

Enter one distinct key and the exact model ID from the assigned provider
in each row's variables in .env. Keep the supplied endpoint values.
The process environment takes precedence. Git ignores .env. Keep credentials
out of prompts, tasks, model names, screenshots and debug logs.

| Agent | Step 2 agent_role | Provider | Key variable | Model variable |
|---|---|---|---|---|
| HYPOTHESIS | STRATEGY_RESEARCHER | NVIDIA | NVIDIA_HYPOTHESIS_API_KEY | NVIDIA_HYPOTHESIS_MODEL |
| MARKET_REGIME | MARKET_ANALYST | NVIDIA | NVIDIA_MARKET_REGIME_API_KEY | NVIDIA_MARKET_REGIME_MODEL |
| SIGNAL_DISCOVERY | TECHNICAL_ANALYST | NVIDIA | NVIDIA_SIGNAL_DISCOVERY_API_KEY | NVIDIA_SIGNAL_DISCOVERY_MODEL |
| RISK_RESEARCH | MACRO_ANALYST | Groq | GROQ_RISK_RESEARCH_API_KEY | GROQ_RISK_RESEARCH_MODEL |
| EVENT_INTERPRETATION | NEWS_ANALYST | Groq | GROQ_EVENT_INTERPRETATION_API_KEY | GROQ_EVENT_INTERPRETATION_MODEL |
| STRATEGY_CRITIC | RISK_CRITIC | Groq | GROQ_STRATEGY_CRITIC_API_KEY | GROQ_STRATEGY_CRITIC_MODEL |

These assignments supersede the provisional workflow names in the Step 2
guide. MACRO_ANALYST is a compatibility label for Risk Research because the
existing enum lacks a dedicated risk researcher. Use the agent name for prompt
selection and the Step 2 label in AgentTask and AgentOutput. Confirm this
mapping before integration. The table shows defaults. Override a provider
in .env with e.g. HYPOTHESIS_PROVIDER=GROQ and set GROQ_HYPOTHESIS_API_KEY
and GROQ_HYPOTHESIS_MODEL. Missing values never trigger provider fallback.

Use `await resolve(task.agent_role, mock=True).complete(task)` with
`resolve` from `tradex_ai.providers.registry` and output_schema set to
AgentOutput. Mock mode skips credential loading. Omitting mock=True selects
the live adapter and may consume credits. Only the selected assignment requires
configuration. Duplicate key values are rejected. A unique key pasted into
the wrong variable cannot be identified offline.

The adapter attaches the Step 2 JSON schema, checks identity and versions,
and measures elapsed_ms locally after validating all required fields. The
critic uses summary for APPROVE, REVISE or REJECT. ProviderError reports
configuration, service or response failures without returning raw SDK errors.

### Offline verification in PowerShell

```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe examples\mock_provider.py
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe main.py
```

The example returns a PARTIAL sample with no analysis. Provider tests
substitute local HTTP responses and synthetic configuration for both SDKs.

## Step 5 research pipeline

The [orchestrator](docs/orchestration.md) runs five [research agents](docs/agents.md)
concurrently, then requests a critique when candidates exist. It returns a
validated ResearchSynthesis. Run the synthetic offline example from PowerShell.

```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe examples\run_research_pipeline.py
.\.venv\Scripts\python.exe -m pytest -q
```

## Local research API and final proposal review

Start the server in PowerShell from the project root.

```powershell
$env:PYTHONPATH = 'src'
$env:TRADEX_LIVE_INFERENCE = '0'
.\.venv\Scripts\python.exe examples\run_api.py
```

Open [Swagger UI](http://127.0.0.1:8000/docs) or
[ReDoc](http://127.0.0.1:8000/redoc). Follow the
[proposal guide](docs/strategy_proposal.md) to create a synthetic run,
retrieve the results and generate an ineligible mock draft. Runs disappear
when the local server stops.

### Provider verification in PowerShell

From the project root, check the local mapping and configuration with no network calls.

```powershell
$env:PYTHONPATH = 'src'
.\.venv\Scripts\python.exe examples\smoke_test_providers.py
```

Optional live checks may consume quota or credits. Only run the following
after configuring your own keys. One small request per configured role is
allowed. No retries or model substitutions occur. The API server uses a
separate inference flag.

```powershell
$env:TRADEX_ENABLE_LIVE_SMOKE_TEST = '1'
try {
    .\.venv\Scripts\python.exe examples\smoke_test_providers.py --confirm-live
} finally {
    Remove-Item Env:TRADEX_ENABLE_LIVE_SMOKE_TEST -ErrorAction SilentlyContinue
}
```
