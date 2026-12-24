# Isolated PostgreSQL setup for Phase 2

These are manual setup instructions for later approval. No step runs during
application startup. Prefer a separate local PostgreSQL instance for testing.
On a shared cluster a login role is cluster-wide and may inherit PUBLIC access
to other databases. Naming checks in the test do not change server privileges.

## 1. Create the login and database

In pgAdmin, select the intended test server. Expand Databases, right-click
postgres and open Query Tool as a provisioning administrator. Confirm the
tab is connected to postgres. Enable Auto-commit. Execute each statement
separately by selecting it and pressing F5. Stop on errors, including an
existing role or database. Do not reuse an unknown database.

```sql
CREATE ROLE tradex_test_runner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
    NOINHERIT NOREPLICATION NOBYPASSRLS;

CREATE DATABASE tradex_test TEMPLATE template0;
```

Refresh Login/Group Roles. Right-click tradex_test_runner, open Properties,
then Definition. Set a new unique password using the password field and save.
Keep it in a password manager. Do not put it in Query Tool, a script, a
connection URL, the project .env, or a shell command.

## 2. Create only the Phase 2 table

Refresh Databases. Right-click tradex_test and open a NEW Query Tool as the
provisioning administrator. Run SELECT current_database(); by itself.
Proceed only if the result is exactly tradex_test. Run the following block
as one selection. If it fails, issue ROLLBACK and investigate. Never run
app/db/init_db.py for this setup because it uses application configuration.

```sql
BEGIN;
DO $guard$
BEGIN
    IF pg_catalog.current_database() <> 'tradex_test' THEN
        RAISE EXCEPTION 'Incorrect database';
    END IF;
END;
$guard$;

REVOKE ALL ON DATABASE tradex_test FROM PUBLIC;
GRANT CONNECT ON DATABASE tradex_test TO tradex_test_runner;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO tradex_test_runner;

CREATE TABLE public.research_runs (
    run_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    objective TEXT NOT NULL,
    universe JSONB NOT NULL DEFAULT '[]'::jsonb,
    timeframe VARCHAR(50) NOT NULL,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    status VARCHAR(30) NOT NULL DEFAULT 'CREATED',
    context_version INTEGER NOT NULL DEFAULT 1
        CHECK (context_version >= 1),

    CHECK (status IN (
        'CREATED',
        'COLLECTING',
        'RESEARCHING',
        'SYNTHESISING',
        'BUILDING',
        'VALIDATING',
        'APPROVAL_PENDING',
        'PAPER_ACTIVE',
        'LIVE_ACTIVE',
        'REJECTED',
        'REVISE',
        'STOPPED',
        'FAILED'
    ))
);

GRANT SELECT, INSERT (objective, universe, timeframe, status),
      UPDATE (status, context_version)
ON TABLE public.research_runs TO tradex_test_runner;
COMMIT;
```

The administrator owns the database and table. The runner receives no
ownership, DELETE, TRUNCATE or schema creation grant.

## 3. Configure the test process

Use an IDE secret provider or environment injection for the test process only.
Leave the application DB_* settings unchanged. No .env.test file is loaded.
The flag is deliberately excluded from the example. Keep it unset until
integration testing has been approved.

| Variable | Value |
| --- | --- |
| TEST_DB_HOST | Host of the isolated server |
| TEST_DB_PORT | Port of that server, e.g. 5432 |
| TEST_DB_NAME | tradex_test |
| TEST_DB_USER | tradex_test_runner |
| TEST_DB_PASSWORD | Dedicated password injected privately |

Only an explicitly approved integration run should set TRADEX_TEST_POSTGRES
to 1. Both connections check the database, session login and current role.
The first transaction forces rollback. The independent read-only connection
then checks both UUIDs. The integration test does not provision anything.

For offline checks only, use the activated virtual environment.

```powershell
python -m unittest tests.test_foundation tests.test_research.LifecycleTests tests.test_research.ResearchApiTests tests.test_isolation
```
