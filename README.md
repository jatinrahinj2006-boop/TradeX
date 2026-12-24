# TradeX backend

TradeX manages research runs and prepares historical research contexts from synthetic data. No research agents, trading engine or
broker integration are included.

## Local setup

Use Python 3.14 and the existing virtual environment from the project root.
For a fresh environment, install the packages pinned in requirements.txt.
In PowerShell, activate the environment and start the development server.

```powershell
.\.venv\Scripts\Activate.ps1
python -m uvicorn main:app --reload
```

Open http://127.0.0.1:8000/docs locally. The API has no authentication.
Keep it on a trusted local interface. Do not send secrets in URLs.

## Configuration

Set DB_HOST, DB_PORT, DB_NAME, DB_USER and DB_PASSWORD in the process
environment or the ignored project-root .env file. Existing environment
variables take precedence. Keep .env private. DB_PORT must be 1 through 65535.
Configuration is checked when a connection is requested. The connection
timeout is five seconds per host. No schema initialization runs at startup.

Leave TRADING_MODE and LIVE_TRADING_ENABLED unset or use PAPER and false.
Startup rejects unsupported modes and attempts to enable live trading.

## HTTP behavior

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

## Verification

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

## Code layout

main.py exposes app for Uvicorn. app/application.py assembles the application
and handles logging and errors. app/api/v1/endpoints/system.py defines the
routes. app/core/config.py validates settings. app/db/connection.py owns
Psycopg connection creation and the shared connectivity query.

## Phase 2 research runs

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


## Research context snapshots (Phase 3C.8)

### Manual installation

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

### Persistence and recovery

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

### PostgreSQL verification

With the migrated isolated database and explicit opt-in described in
TEST_DATABASE.md, run `python -m unittest tests.test_research_snapshot_postgres tests.test_research -v`.
The tests inspect the installed migration, use nested savepoints inside
forced rollback and check cleanup from an independent connection. They do
not create tables, commit fixtures, or prove cross-session committed visibility,
restart durability, or concurrent writer behavior. Leave TRADEX_TEST_POSTGRES
unset for offline discovery.


## Research data acquisition and orchestration (Phase 3C.9)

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

### Roadmap

The current workflow ends at a validated, persisted research context.
Future research agents can consume that context before synthesis, ranking
and strategy validation. These stages remain outside collection.
