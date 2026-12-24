<p align="center">
  <img src="assets/tradex-logo.png" alt="TradeX Logo" width="160" />
</p>

# TradeX

Integrated TradeX implementation on the `backend-integration` branch. The repository combines:

- **Backend API, database tooling, and research phases 2?4A**: `app/`, `scripts/db/`, `docs/database/`, `tests/`
- **Backtesting, research sweeps, proposal adapter, and review dashboard**: `backtesting/`, `research/`, `proposal_adapter/`, `frontend/`, `assets/` ? see [HANDOFF.md](HANDOFF.md), [backtesting/README.md](backtesting/README.md), [research/README.md](research/README.md), and [proposal_adapter/README.md](proposal_adapter/README.md)
- **Member 2 AI research subsystem**: `src/tradex_ai/`, `examples/`, `pytest.ini`, and AI docs in `docs/` ? see [docs/final_architecture.md](docs/final_architecture.md), [docs/deployment_and_handoff.md](docs/deployment_and_handoff.md), and [docs/testing_and_validation.md](docs/testing_and_validation.md)

The backend API and the AI research subsystem are separate local applications. The backend starts with `python -m uvicorn main:app --reload`. The AI research subsystem runs with `PYTHONPATH=src` (see [AI research subsystem](#ai-research-subsystem-member-2) below). Backtesting, research, and proposal adapter usage is documented in the component READMEs linked above.

## Backend API, database, and research phases 2?4A

TradeX manages research runs and prepares historical research contexts from synthetic data. No production research agents, trading engine or
broker integration are included.

### Local setup

Use Python 3.14 and the existing virtual environment from the project root.
For a fresh environment, install the packages pinned in requirements.txt.
In PowerShell, activate the environment and start the development server.

```powershell
.\.venv\Scripts\Activate.ps1
python -m uvicorn main:app --reload
```

Open http://127.0.0.1:8000/docs locally. The API has no authentication.
Keep it on a trusted local interface. Do not send secrets in URLs.

### Configuration

Set DB_HOST, DB_PORT, DB_NAME, DB_USER and DB_PASSWORD in the process
environment or the ignored project-root .env file. Existing environment
variables take precedence. Keep .env private. DB_PORT must be 1 through 65535.
Configuration is checked when a connection is requested. The connection
timeout is five seconds per host. No schema initialization runs at startup.

Leave TRADING_MODE and LIVE_TRADING_ENABLED unset or use PAPER and false.
Startup rejects unsupported modes and attempts to enable live trading.

### HTTP behavior

| Request | Result |
| --- | --- |
| GET / | Original welcome message |
| GET /health | 200 when the application responds, independent of PostgreSQL |
| GET /db-check | 200 with connection status and database name, or 503 on configuration or database failure |
| POST /api/v1/trading/live/activate | Always 403 |

Errors use a JSON detail field. Unexpected application failures return a
generic 500. The tradex logger records method, route template, status and
duration without request bodies, query strings or raw database errors.
Uvicorn access logs are separate.

### Verification

Run the automated suite with the standard library test runner.

```powershell
python -m unittest discover -s tests -v
```

The suite mocks PostgreSQL. For a separate check against the configured
database, run the following command.

```powershell
python db_test.py
```

This executes SELECT current_database() and returns exit code 0 on success
or 1 on connection failure. It does not print connection details.

### Code layout

main.py exposes app for Uvicorn. app/application.py assembles the application
and handles logging and errors. app/api/v1/endpoints/system.py defines the
routes. app/core/config.py validates settings. app/db/connection.py owns
Psycopg connection creation and the shared connectivity query.

### Phase 2 research runs

POST /api/v1/research-runs creates a new record on each successful request.
Send application/json with exactly these fields.

```json
{
  "objective": "Investigate trend-following behavior",
  "universe": ["ASSET_A", "ASSET_B"],
  "timeframe": "1d"
}
```

Text is trimmed and must be nonblank. Supply at least one instrument.
Instrument identifiers are case-sensitive and must be unique after trimming.
Timeframe is a free-form label of up to 50 characters.

The 201 response includes the submitted fields plus run_id (UUID), started_at
(timezone-aware timestamp), status (CREATED) and context_version (1).
GET /api/v1/research-runs/{run_id} returns the same representation with 200.
Unknown UUIDs return 404, invalid inputs 422, conflicts 409 and connection
failures 503. Retrying a POST may create a distinct run.

Creation starts no jobs. Internal transitions check status and context version
before updating a row. Restarting from REVISE increments context_version.
The existing table retains separate runs and their current state. It has no
transition journal. There is no public status update or trading activation.

Future contract only, GET /api/v1/research-runs/{run_id}/findings will return
FindingsResponse with run_id and a findings array, empty for a known run
without findings and 404 for an unknown run. The route is not registered.

The optional PostgreSQL integration test requires a dedicated tradex_test
database and separate test credentials. See [isolated test setup](TEST_DATABASE.md)
for the manual pgAdmin steps, SQL, configuration and offline checks. The
test checks both connection identities, forces rollback, and verifies the
two generated IDs are absent using a second read-only connection.


### Research context snapshots (Phase 3C.8)

#### Manual installation

Apply [migration 001](app/db/migrations/001_research_context_snapshots.sql)
once per database, after creating public.research_runs and before using
research preparation. Startup does not apply migrations or backfill runs.

1. Provision the isolated database following [TEST_DATABASE.md](TEST_DATABASE.md).
   In pgAdmin, open Query Tool for tradex_test as the schema owner. Verify
   the selected database and existing parent table with
   `SELECT current_database(), to_regclass('public.research_runs');`.
2. Open the migration SQL file in that Query Tool, execute it and commit
   if auto-commit is off. Stop on any error. If a table already exists,
   inspect its definition before proceeding.
3. In tradex_test only, grant the existing isolated role access.

   ```sql
   GRANT SELECT, INSERT ON public.research_context_snapshots TO tradex_test_runner;
   ```

4. For an approved application deployment, repeat the database and parent
   table checks on the intended target, apply the same migration as owner,
   and grant SELECT and INSERT to the configured application role. Keep
   ownership and UPDATE/DELETE privileges separate from runtime access.
   Treat snapshot contents as sensitive portfolio data.

#### Persistence and recovery

Successful preparation writes a canonical UTF-8 JSON snapshot and transitions
the original COLLECTING run to RESEARCHING in one transaction. The primary key
is (run_id, context_version). Duplicate writes conflict. Earlier versions
remain stored. SHA-256 detects accidental corruption. Anyone able to replace
both payload and checksum could forge a new pair.

Use `recover_research_data(run_id, expected_context_version=version)` from
`app.services.research_data_service` for an active RESEARCHING run. It reads
the exact version, checks integrity and restores the context and diagnostics
without provider access. Recheck the version before subsequent writes.
Legacy runs without snapshots raise ResearchSnapshotNotFound. Never substitute
fresh data. After an uncertain commit, inspect the run and attempt exact
recovery before retrying preparation.

#### PostgreSQL verification

With the migrated isolated database and explicit opt-in described in
TEST_DATABASE.md, run `python -m unittest tests.test_research_snapshot_postgres tests.test_research -v`.
The tests inspect the installed migration, use nested savepoints inside
forced rollback and check cleanup from an independent connection. They do
not create tables, commit fixtures, or prove cross-session committed visibility,
restart durability, or concurrent writer behavior. Leave TRADEX_TEST_POSTGRES
unset for offline discovery.


### Research data acquisition and orchestration (Phase 3C.9)

Call `collect_and_prepare_research_data` in `app.services.research_data_orchestrator`
with an existing run ID, a DataQualityRequest, the expected context version,
an explicit ProviderRegistry and optionally expected bars. Callers can choose
`build_sample_registry()` for the four offline SAMPLE providers. No connector
is selected automatically. Creating a run through HTTP still starts no work.

The orchestrator checks the run scope, version and optional schedule before
moving CREATED to COLLECTING. An explicit retry can begin in COLLECTING.
The acquisition service resolves all four category/source pairs before fetching
each once with the same historical window. It expects tuples for market,
news and macro and one portfolio snapshot. Provider exceptions and malformed
responses abort acquisition. A successful empty news tuple is valid.
Quality counts cover only observations returned by providers.

The original collecting run is used for quality evaluation and atomic snapshot
persistence. No transaction spans provider calls in application use. A provider
failure raises DataAcquisitionError for expected lookup, runtime, validation
or I/O failures. A quality failure returns diagnostics with no context.
Neither finalizes the run. Retry explicitly with the request and version.
Concurrent attempts can fetch twice across workers, but only one guarded
transition can succeed. After a conflict or uncertain commit, check the run.
For RESEARCHING call `recover_research_data` with the exact version. It does
not fetch provider data. Use the existing explicit revision transition before
collecting a new revision.

Run `python -m unittest tests.test_acquisition tests.test_research_data_orchestrator -v`
for offline acquisition, preparation and simulated contention checks. The
separate opt-in snapshot suite exercises the orchestrator with forced rollback.

### Research agent foundation (Phase 4A)

The internal service runs explicitly registered, trusted local Python implementations.
Only tests supply mock agents. There is no default registry, HTTP route, model call,
background worker, findings write or automatic lifecycle transition.

Call the service with a populated AgentRegistry and an active RESEARCHING run.

```python
from app.services.research_agent_service import execute_research_agents

batch = execute_research_agents(
    run_id, expected_context_version=version, registry=registry,
)
```

Recovery reads the exact stored version once. AgentInput contains an immutable
projection of accepted SAMPLE observations, the historical scope and a shared
catalogue. It excludes the quality report and resolution diagnostics. Use
`request.catalogue` entries directly as FindingDraft evidence. Entries follow
market, news, macro and portfolio order, preserving each recovered tuple's order.
Copied references and references from other attempts are invalid. The digest
covers the complete typed observation including revision and Decimal scale.
Membership confirms provenance, not the truth of a claim.

Register one ResearchAgent per AgentType with a stable version (1-64 characters).
Its synchronous execute method returns a tuple of up to 100 FindingDraft objects.
Each claim has 1-4000 characters and cites 1-100 distinct issued references.
Optional confidence uses Decimal from 0 to 1 with up to three decimal places.
The framework assigns deterministic UUIDs and orders findings by ID within each role.

Hypothesis, market regime, signal discovery, risk research and event interpretation
execute independently in that order. The strategy critic receives all five sets
of validated findings only if all five succeed. A successful empty tuple is valid.
Expected agent failures and invalid outputs produce sanitized diagnostics. A failed
batch exposes `usable_findings=None`. Inspect `results` for diagnostics. Registry
integrity failures, stale runs and unexpected programming errors abort the call.
Retry explicitly to recover again. The final run check cannot reserve a version
for later writes. Future persistence must check the run atomically.

Protocols and frozen contracts provide no sandbox. Register only reviewed offline
code. Agents must never access credentials, databases, external services or trading
facilities. Agent results exist only in memory.

Run the focused offline checks with
`python -m unittest tests.test_agent_contracts tests.test_agent_registry tests.test_research_agent_service -v`.

#### Roadmap

Future milestones include version-bound findings persistence, research implementations,
synthesis, ranking and strategy validation.

## AI research subsystem (Member 2)

The original `origin/ai-agents` README is preserved below. Its standalone entry point and provider configuration remain unchanged; use `PYTHONPATH=src` as described. The integrated root `main.py` keeps the backend `app` export and also prints the AI subsystem startup confirmation when executed directly.

### AI Research Subsystem

TradeX runs five research roles concurrently, critiques their hypotheses and
scores the evidence. A second call to the same critic reviews each assembled
proposal before eligibility is decided. The local service has no trading or
backtesting engine. Start in offline mode. Python 3.11+ is required for
StrEnum and the Windows checks used Python 3.14.

#### Project map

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

#### First setup in Windows Command Prompt

Run these commands from the project root with Python installed.

```bat
python -m venv .venv
.venv\Scripts\activate.bat
python -m pip install -r requirements.txt
python main.py
```

#### Run again in Command Prompt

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

### Step 3 provider configuration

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

#### Offline verification in PowerShell

```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe examples\mock_provider.py
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe main.py
```

The example returns a PARTIAL sample with no analysis. Provider tests
substitute local HTTP responses and synthetic configuration for both SDKs.

### Step 5 research pipeline

The [orchestrator](docs/orchestration.md) runs five [research agents](docs/agents.md)
concurrently, then requests a critique when candidates exist. It returns a
validated ResearchSynthesis. Run the synthetic offline example from PowerShell.

```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe examples\run_research_pipeline.py
.\.venv\Scripts\python.exe -m pytest -q
```

### Local research API and final proposal review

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

#### Provider verification in PowerShell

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
