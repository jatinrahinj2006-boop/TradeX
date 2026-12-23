# TradeX backend

Phase 2 adds research run management to the FastAPI foundation. No research agents, trading engine or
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
