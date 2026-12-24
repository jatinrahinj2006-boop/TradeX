# TradeX Existing PostgreSQL Database Audit

**Audit date:** 2026-12-24
**Scope:** local PostgreSQL 19.0 server on `localhost:5432`, databases `tradex_test` and `backend_db`, plus repository database usage on `master` (see repository note below).
**Mode:** read-only catalog queries (`default_transaction_read_only = on`); exact `count(*)` per table. No database content, schema, role, or setting was changed. Credentials were read from the ignored local `.env` for inspection only and are never reproduced in this document.

> **Repository note.** The configured workspace folder (`Default Project`) was empty. The TradeX backend repository was located at `C:\Users\fular\backend-project`. It is on branch **`master`** (HEAD `ed5d19d`), has **no remote, no tag, no stash and no `integration/member2-complete` branch**. It carries uncommitted Member 2 Phase 4A work (`README.md` modified; untracked `app/agents/*`, `app/schemas/agents.py`, `app/services/research_agent_service.py` and their tests). Those files were inspected only and left untouched. The repository contains the research backend only: no frontend, no backtesting engine folder and no Member 3 market-data pipeline folder are present in this working tree.

---

## 1. Executive summary

| Item | Finding |
| --- | --- |
| PostgreSQL server | PostgreSQL **19.0** (x86_64-windows), port 5432, service running |
| Databases with TradeX tables | **`tradex_test`** (2 tables) and **`backend_db`** (6 tables) |
| Rows in every table | **0 rows in both databases** (10 tables total) |
| Database sizes | `tradex_test` 8,399 kB; `backend_db` 8,423 kB (almost entirely system catalog) |
| Extensions installed | Only `plpgsql` 1.0. No `pgcrypto` needed: `gen_random_uuid()` is core since PostgreSQL 13 |
| ORM / migration tool | **None** — raw `psycopg` 3.3.11, parameterized SQL, hand-run SQL. No SQLAlchemy, Alembic, or migration tracking table |
| Runtime database roles | `postgres` (superuser, used in app `.env`) and `tradex_test_runner` (least-privilege test role) |
| Schema reproducibility | **Not reproducible from Git as found**: schema was split between `app/db/init_db.py`, `TEST_DATABASE.md` and one SQL migration; the two databases have different table sets |
| Configuration drift | Local `.env` points the app at `backend_db` as `postgres`; tests and README describe isolated `tradex_test` as `tradex_test_runner`. `backend_db` has **no `research_context_snapshots` table**, so snapshot operations would fail there |
| Views / functions / triggers / sequences / RLS / policies | None in either database |
| Data-loss risk right now | **Low** — zero rows. Still backed up and verified (see `BACKUP_AND_RESTORE.md`) |
| Supabase Free suitability | **Suitable** for current size and team, with caveats: 500 MB limit vs <9 MB used, pause after 7 days low activity, no automatic backups, port 6543 transaction pooler for IPv4-only networks, Postgres 17 vs local 19 |

---

## 2. Local PostgreSQL server

| Property | Value |
| --- | --- |
| Version string | `PostgreSQL 19.0 on x86_64-windows, compiled by msvc-19.44.35230, 64-bit` |
| `server_version_num` | `190000` |
| Server encoding | `UTF8` |
| Locale (`lc_collate` / `lc_ctype` at DB level) | `English_United States.1252` / `English_United States.1252` |
| Time zone | `Asia/Calcutta` (+05:30) |
| Started (postmaster) | 2026-12-23 21:46:00 +05:30 |
| Port / listen address | 5432; `listen_addresses = '*'` |
| TLS | `ssl = off` (local only) |
| Authentication | `pg_hba.conf`: `scram-sha-256` for local socket, `127.0.0.1/32` and `::1/128` only. No remote host entries, so despite `listen_addresses='*'` only loopback/local connections match `pg_hba` |
| Password encryption | `scram-sha-256` |
| `max_connections` / `shared_buffers` | 100 / 128 MB |
| `search_path` | `"$user", public` |
| `wal_level` | `replica` |
| Installed PostgreSQL binaries | `C:\Program Files\PostgreSQL\19\bin` (`psql`, `pg_dump`, `pg_restore`, `pg_restore` archive version 1.16) |

### 2.1 Databases

| Database | Owner | Size (bytes) | Encoding | Connect limit | ACL summary |
| --- | --- | --- | --- | --- | --- |
| `tradex_test` | `postgres` | 8,600,095 (8,399 kB) | UTF8 | -1 (unlimited) | `postgres=CTc`, `tradex_test_runner=c` (CONNECT only) |
| `backend_db` | `postgres` | 8,624,671 (8,423 kB) | UTF8 | -1 | `NULL` (PostgreSQL defaults: PUBLIC connect/temp) |
| `postgres` | `postgres` | 8,288,799 (8,095 kB) | UTF8 | -1 | no user tables, functions, large objects or event triggers; only `plpgsql` |
| `template0` / `template1` | `postgres` | 7,937 kB / 8,175 kB | UTF8 | -1 / -1 | templates |

### 2.2 Cluster roles

| Role | Attributes |
| --- | --- |
| `postgres` | SUPERUSER, INHERIT, CREATEROLE, CREATEDB, LOGIN, REPLICATION, BYPASSRLS; no connection limit |
| `tradex_test_runner` | LOGIN only: NOSUPERUSER, NOINHERIT, NOCREATEDB, NOCREATEROLE, NOREPLICATION, NOBYPASSRLS; no connection limit |
| Built-in `pg_*` roles | `pg_checkpoint`, `pg_create_subscription`, `pg_database_owner`, `pg_execute_server_program`, `pg_maintain`, `pg_monitor`, `pg_read_all_data`, `pg_read_all_settings`, `pg_read_all_stats`, `pg_read_server_files`, `pg_signal_autovacuum_worker`, `pg_signal_backend`, `pg_stat_scan_tables`, `pg_use_reserved_connections`, `pg_write_all_data`, `pg_write_server_files` |

No TradeX owner, application, research, market-data or read-only roles exist on the local cluster yet (they are prepared in `scripts/db/01_roles.sql`).

### 2.3 Extensions

| Database | Extensions |
| --- | --- |
| `tradex_test` | `plpgsql` 1.0 (schema `pg_catalog`) |
| `backend_db` | `plpgsql` 1.0 |
| `postgres` | `plpgsql` 1.0 |

`gen_random_uuid()` works without `pgcrypto` because it is a core function since PostgreSQL 13; this is confirmed by both live databases installing no extension other than `plpgsql`.

---

## 3. Database inventory

### 3.1 Schemas

| Database | Schema | Owner | ACL |
| --- | --- | --- | --- |
| `tradex_test` | `public` | `pg_database_owner` | `pg_database_owner=UC`, `tradex_test_runner=U` (CREATE revoked from PUBLIC) |
| `backend_db` | `public` | `pg_database_owner` | `pg_database_owner=UC`, `PUBLIC=U` (default) |

No non-system schemas exist. Default privileges (`pg_default_acl`) are empty in both databases.

### 3.2 `tradex_test` — 2 tables, 0 rows

Tables are owned by `postgres`. Exact row counts: `research_runs` = 0, `research_context_snapshots` = 0.

#### `public.research_runs`

| # | Column | Type | Null | Default |
| --- | --- | --- | --- | --- |
| 1 | `run_id` | `uuid` | NOT NULL | `gen_random_uuid()` |
| 2 | `objective` | `text` | NOT NULL | — |
| 3 | `universe` | `jsonb` | NOT NULL | `'[]'::jsonb` |
| 4 | `timeframe` | `varchar(50)` | NOT NULL | — |
| 5 | `started_at` | `timestamptz` | NOT NULL | `now()` |
| 6 | `status` | `varchar(30)` | NOT NULL | `'CREATED'` |
| 7 | `context_version` | `integer` | NOT NULL | `1` |

- Primary key: `research_runs_pkey (run_id)`
- Checks: `context_version >= 1`; `status IN ('CREATED','COLLECTING','RESEARCHING','SYNTHESISING','BUILDING','VALIDATING','APPROVAL_PENDING','PAPER_ACTIVE','LIVE_ACTIVE','REJECTED','REVISE','STOPPED','FAILED')`
- Indexes: `research_runs_pkey` only (unique btree on `run_id`)
- Foreign keys: none
- Size: 40 kB total (8,192 bytes heap, 16 kB indexes/toast included)
- Grants: `postgres` all; `tradex_test_runner`: table `SELECT`, column `INSERT (objective, universe, timeframe, status)`, column `UPDATE (status, context_version)`

#### `public.research_context_snapshots`

| # | Column | Type | Null | Default |
| --- | --- | --- | --- | --- |
| 1 | `run_id` | `uuid` | NOT NULL | — |
| 2 | `context_version` | `integer` | NOT NULL | — |
| 3 | `schema_version` | `integer` | NOT NULL | — |
| 4 | `payload` | `bytea` | NOT NULL | — |
| 5 | `payload_sha256` | `bytea` | NOT NULL | — |
| 6 | `created_at` | `timestamptz` | NOT NULL | `CURRENT_TIMESTAMP` |

- Primary key: `research_context_snapshots_pkey (run_id, context_version)`
- Foreign key: `research_context_snapshots_run_id_fkey (run_id) REFERENCES research_runs(run_id) ON DELETE RESTRICT`
- Checks: `context_version >= 1`; `schema_version >= 1`; `octet_length(payload) > 0`; `octet_length(payload_sha256) = 32`
- Indexes: `research_context_snapshots_pkey` only
- Size: 112 kB total (8,192 bytes heap)
- Grants: `postgres` all; `tradex_test_runner`: table `SELECT, INSERT`
- Insert-only by design; no UPDATE/DELETE grant to the runner role

#### Other objects in `tradex_test`

No sequences, views, materialized views, functions/procedures, triggers, RLS policies, comments, or event triggers. 22 constraint entries (13 NOT NULL, 2 PK, 6 CHECK, 1 FK — includes PG19's catalogued NOT NULL entries).

### 3.3 `backend_db` — 6 tables, 0 rows

Tables are owned by `postgres`; no grants exist to any non-owner role (PUBLIC has none on tables, only schema USAGE by default). Exact row counts: 0 for all six tables. Each table is 16 kB total (0 bytes heap, one 8 kB primary-key index).

#### `public.research_runs` — identical definition to `tradex_test.research_runs` (7 columns, same defaults/checks/PK). No snapshot table here.

#### `public.agent_findings`

| # | Column | Type | Null | Default |
| --- | --- | --- | --- | --- |
| 1 | `finding_id` | `uuid` | NOT NULL | `gen_random_uuid()` |
| 2 | `run_id` | `uuid` | NOT NULL | — |
| 3 | `agent_type` | `varchar(50)` | NOT NULL | — |
| 4 | `claim` | `text` | NOT NULL | — |
| 5 | `evidence_refs` | `jsonb` | NOT NULL | `'[]'::jsonb` |
| 6 | `confidence` | `numeric(4,3)` | NULL | — |
| 7 | `created_at` | `timestamptz` | NOT NULL | `now()` |

- PK `agent_findings_pkey (finding_id)`
- FK `agent_findings_run_id_fkey (run_id) REFERENCES research_runs(run_id) ON DELETE RESTRICT`
- Checks: `confidence >= 0 AND confidence <= 1`; `agent_type IN ('HYPOTHESIS','MARKET_REGIME','SIGNAL_DISCOVERY','RISK_RESEARCH','EVENT_INTERPRETATION','STRATEGY_CRITIC')`

#### `public.strategy_versions`

| # | Column | Type | Null | Default |
| --- | --- | --- | --- | --- |
| 1 | `strategy_id` | `uuid` | NOT NULL | `gen_random_uuid()` |
| 2 | `version` | `integer` | NOT NULL | `1` |
| 3 | `rules` | `jsonb` | NOT NULL | — |
| 4 | `parameters` | `jsonb` | NOT NULL | `'{}'::jsonb` |
| 5 | `universe` | `jsonb` | NOT NULL | `'[]'::jsonb` |
| 6 | `timeframe` | `varchar(50)` | NOT NULL | — |
| 7 | `parent_version` | `integer` | NULL | — |
| 8 | `created_at` | `timestamptz` | NOT NULL | `now()` |

- PK `strategy_versions_pkey (strategy_id, version)`
- FK `strategy_versions_strategy_id_parent_version_fkey (strategy_id, parent_version) REFERENCES strategy_versions(strategy_id, version) ON DELETE RESTRICT`
- Check: `version >= 1`

#### `public.experiments`

| # | Column | Type | Null | Default |
| --- | --- | --- | --- | --- |
| 1 | `experiment_id` | `uuid` | NOT NULL | `gen_random_uuid()` |
| 2 | `strategy_id` | `uuid` | NOT NULL | — |
| 3 | `strategy_version` | `integer` | NOT NULL | — |
| 4 | `data_range` | `jsonb` | NOT NULL | `'{}'::jsonb` |
| 5 | `config` | `jsonb` | NOT NULL | `'{}'::jsonb` |
| 6 | `metrics` | `jsonb` | NOT NULL | `'{}'::jsonb` |
| 7 | `result` | `jsonb` | NOT NULL | `'{}'::jsonb` |
| 8 | `code_version` | `varchar(100)` | NULL | — |
| 9 | `model_version` | `varchar(100)` | NULL | — |
| 10 | `created_at` | `timestamptz` | NOT NULL | `now()` |

- PK `experiments_pkey (experiment_id)`
- FK `experiments_strategy_id_strategy_version_fkey (strategy_id, strategy_version) REFERENCES strategy_versions(strategy_id, version) ON DELETE RESTRICT`

#### `public.deployments`

| # | Column | Type | Null | Default |
| --- | --- | --- | --- | --- |
| 1 | `deployment_id` | `uuid` | NOT NULL | `gen_random_uuid()` |
| 2 | `strategy_id` | `uuid` | NOT NULL | — |
| 3 | `strategy_version` | `integer` | NOT NULL | — |
| 4 | `mode` | `varchar(20)` | NOT NULL | `'PAPER'` |
| 5 | `approval` | `jsonb` | NOT NULL | `'{}'::jsonb` |
| 6 | `status` | `varchar(20)` | NOT NULL | `'PENDING'` |
| 7 | `started_at` | `timestamptz` | NULL | — |
| 8 | `stopped_at` | `timestamptz` | NULL | — |
| 9 | `created_at` | `timestamptz` | NOT NULL | `now()` |

- PK `deployments_pkey (deployment_id)`
- FK `deployments_strategy_id_strategy_version_fkey (strategy_id, strategy_version) REFERENCES strategy_versions(strategy_id, version) ON DELETE RESTRICT`
- Checks: `mode IN ('PAPER','LIVE')`; `status IN ('PENDING','ACTIVE','STOPPED','FAILED','REJECTED')`; `stopped_at IS NULL OR started_at IS NULL OR stopped_at >= started_at` (named `deployments_check`)

#### `public.trade_outcomes`

| # | Column | Type | Null | Default |
| --- | --- | --- | --- | --- |
| 1 | `decision_id` | `uuid` | NOT NULL | `gen_random_uuid()` |
| 2 | `deployment_id` | `uuid` | NULL | — |
| 3 | `order_fill_refs` | `jsonb` | NOT NULL | `'[]'::jsonb` |
| 4 | `realised_outcome` | `jsonb` | NOT NULL | `'{}'::jsonb` |
| 5 | `costs` | `jsonb` | NOT NULL | `'{}'::jsonb` |
| 6 | `review_status` | `varchar(30)` | NOT NULL | `'PENDING'` |
| 7 | `created_at` | `timestamptz` | NOT NULL | `now()` |

- PK `trade_outcomes_pkey (decision_id)`
- FK `trade_outcomes_deployment_id_fkey (deployment_id) REFERENCES deployments(deployment_id) ON DELETE RESTRICT`
- Check: `review_status IN ('PENDING','REVIEWED','NEEDS_FOLLOW_UP')`

#### Other objects in `backend_db`

No sequences, views, materialized views, functions/procedures, triggers, RLS policies, comments or event triggers. 61 constraint entries, 6 PK indexes (one per table); no secondary indexes, no indexes on foreign-key columns. 51 index entries in `pg_index` including system TOAST indexes.

### 3.4 Grants matrix (live, both databases)

| Object | `postgres` (owner) | `tradex_test_runner` | PUBLIC | Other roles |
| --- | --- | --- | --- | --- |
| `tradex_test.research_runs` | ALL | table SELECT; column INSERT(objective, universe, timeframe, status); column UPDATE(status, context_version) | none | none |
| `tradex_test.research_context_snapshots` | ALL | table SELECT, INSERT | none | none |
| `backend_db.*` (6 tables) | ALL | none | none | none |
| `tradex_test` database | ALL | CONNECT | none | — |
| `tradex_test` schema `public` | owner via `pg_database_owner` | USAGE | no CREATE | — |
| `backend_db` schema `public` | owner via `pg_database_owner` | — | USAGE | — |

---

## 4. Repository and environment audit

### 4.1 Database-related files

| File | Role |
| --- | --- |
| `app/core/config.py` | Settings: loads `.env` without overriding process env; `get_database_config()` reads `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`; validates port 1–65535; errors never include values |
| `app/db/connection.py` | `get_connection()` → `psycopg.connect(**config, connect_timeout=5)`; `check_database()` → `SELECT current_database()`; raises `DatabaseUnavailable` |
| `app/db/init_db.py` | Manual `create_tables()` executing `CREATE TABLE IF NOT EXISTS` for 6 tables (the schema currently present in `backend_db`); **no grants, no tracking, not run at startup** |
| `app/db/migrations/001_research_context_snapshots.sql` | Manual migration creating `research_context_snapshots` (present in `tradex_test` only) |
| `app/repositories/research_repository.py` | Parameterized INSERT/SELECT and guarded UPDATE on `public.research_runs`; optimistic locking on `status` + `context_version` |
| `app/repositories/research_snapshot_repository.py` | Transactional `UPDATE run` + `INSERT snapshot`; insert-only; exact-version recovery query joining both tables |
| `app/api/v1/endpoints/system.py` | `GET /`, `/health` (no DB), `/db-check` (DB health), `POST /api/v1/trading/live/activate` (always 403) |
| `app/application.py` | Maps `DatabaseUnavailable` → 503, `ResearchConflict` → 409, `RunNotFound` → 404; sanitized logging |
| `db_test.py` | Manual connectivity check (`SELECT current_database()`), never prints connection details |
| `tests/postgres_support.py` | Opt-in (`TRADEX_TEST_POSTGRES=1`) isolated connection to `tradex_test` as `tradex_test_runner`; verifies database/user/role identity; forces rollback |
| `tests/test_research_snapshot_postgres.py`, `tests/test_research.py::PostgreSQLTests` | Opt-in savepoint integration tests; rollback only |
| `tests/test_foundation.py`, `tests/test_isolation.py`, `tests/test_research.py`, etc. | Offline tests mocking PostgreSQL |
| `TEST_DATABASE.md` | Manual provisioning SQL for `tradex_test` role/DB/table + grants (duplicates DDL) |
| `README.md` | Setup, config, HTTP behavior, Phase 2/3C/4A contracts, manual migration instructions |
| `requirements.txt` | `psycopg==3.3.11`, `psycopg-binary==3.3.11`, `python-dotenv==1.2.4`; no ORM, no pool, no migration library. File is UTF-16 LE encoded |
| `.env` (ignored) | `DB_HOST=localhost`, `DB_PORT=5432`, `DB_NAME=backend_db`, `DB_USER=postgres`, `DB_PASSWORD` (present, masked) |
| `.gitignore` | Excluded `.venv/`, `.env`, `__pycache__/`, `*.pyc`, `.env.test*`; verified `.env` is ignored by Git |

No database setup shell/PowerShell scripts existed before this task. No `.env` file is tracked.

### 4.2 Subsystem ownership and actual storage

| Subsystem | Owner | Database use today | Non-PostgreSQL storage |
| --- | --- | --- | --- |
| Research run lifecycle + REST API (`research_runs`, snapshot persistence) | Shared backend (Member 2 area of work) | **PostgreSQL** via `research_repository` / `research_snapshot_repository`; runtime schema only works on the full schema (`research_runs` + `research_context_snapshots`) | — |
| Member 2 AI research agents / StrategyProposal generation | Member 2 | **Indirect**: agents run in-process, receive recovered snapshot context, results are **in memory only**; no findings persistence yet (`agent_findings` table unused, 0 rows) | Sample observations as JSON files |
| Research data acquisition / quality / validation (SAMPLE providers) | Member 2 | No direct DB access; providers are file-based | 4 JSON fixtures: `app/data/samples/{market,news,macro,portfolio}.json` (~6.1 kB total) |
| Market data pipeline / Risk Gate | Member 3 | **Not in this repository and no database tables yet.** No DB connectivity exists for this subsystem | No CSV, Parquet, SQLite or DuckDB anywhere in the repo; only the JSON sample fixtures |
| Backtesting engine / StrategyProposal adapter / frontend | Member 1 | **Not present in this working tree.** Schema contains unused tables (`strategy_versions`, `experiments`, `deployments`, `trade_outcomes`) from `init_db.py` with 0 rows and no code references | Frontend has no database access in this repo; no frontend files present |

Search results: `psycopg` / SQL strings only in the files listed in 4.1. No ORM imports, no `sqlite`, `duckdb`, `parquet`, or CSV usage anywhere in `app/` or `tests/`.

### 4.3 Configuration drift observed

1. `.env` selects **`backend_db`** as **`postgres`** (superuser) — but `backend_db` lacks `research_context_snapshots`. Preparing research data or recovering snapshots would raise `DatabaseUnavailable`.
2. `README.md` / `TEST_DATABASE.md` / opt-in tests assume **`tradex_test`** as **`tradex_test_runner`**.
3. `tradex_test` has `research_runs` + `research_context_snapshots`; `backend_db` has `research_runs` + five other tables.
4. `research_runs` DDL exists in three places (`init_db.py`, `TEST_DATABASE.md`, live DB); `research_context_snapshots` in one SQL file; the other five tables only in `init_db.py`.
5. `init_db.py` creates tables without the least-privilege grants documented in `TEST_DATABASE.md`.

---

## 5. Migration compatibility assessment (Supabase PostgreSQL)

| Topic | Local reality | Supabase Free reality (checked 2026-12-24) | Assessment / required change |
| --- | --- | --- | --- |
| PostgreSQL version | 19.0 | New projects default to **17**; 15 and 17 supported; 19 not offered | **Compatible for this schema.** Only core features are used (uuid, jsonb, bytea, numeric, timestamptz, CHECK, FK, `gen_random_uuid()`, `now()`), no PG18/19-only syntax. Schema will be created by the portable SQL migrations, not restored from the PG19 dump |
| Dump/restore cross-version | `pg_dump` 19 custom archive (format 1.16) emits `SET transaction_timeout = 0;` and other 19-era settings | PG17 understands `transaction_timeout`; PG15 does not. Older `pg_restore` may not read archive 1.16 | For data (currently 0 rows): load data-only through a PG17-compatible path or CSV/`COPY`; do **not** rely on the PG19 archive to create Supabase schema. Schema comes from migrations |
| Extensions | `plpgsql` only; `gen_random_uuid()` core | `pgcrypto` etc. available but unnecessary; `plpgsql` default | **No extension required.** Do not run `CREATE EXTENSION` (needs elevated privilege and adds nothing) |
| Collation / locale | `English_United States.1252` | Supabase images typically UTF-8 locales (e.g. en_US.UTF-8/C.UTF-8) | Low risk: status/timeframe values are ASCII; no locale-sensitive indexes, no `citext`; text ordering may differ — verify if locale-dependent sorting is added later |
| Ownership | Tables owned by `postgres`; runner only has grants | Objects created via SQL editor / `postgres` belong to `postgres`; `postgres` is administrator (not superuser) | Introduce `tradex_owner` (NOLOGIN) owning tables, `tradex_migrator` LOGIN inheriting it, and run migrations with `tradex_owner` as effective owner (`scripts/db/migrate.py` does `SET LOCAL ROLE tradex_owner` when permitted) |
| Roles/permissions | `postgres` superuser in `.env`; `tradex_test_runner` least privilege in `tradex_test` | `postgres` can create roles but is not superuser; custom LOGIN roles are supported through the shared pooler using `<role>.<project-ref>` as username | Create dedicated roles (`tradex_app`, `tradex_research`, `tradex_marketdata`, `tradex_ro`, `tradex_migrator`, `tradex_owner`); never share `postgres`; set passwords interactively (`\password`), never in SQL files |
| Default/Data API exposure | No Data API locally | `public` tables can be reachable via PostgREST if grants exist to `anon`/`authenticated`/`service_role`; since 30 Oct 2026 new tables in `public` no longer receive automatic grants on new projects, but existing projects/tables may keep them | `scripts/db/02_grants.sql` revokes all on TradeX tables from `anon`, `authenticated`, `service_role` when they exist; TradeX does not use Supabase Auth, Storage, Realtime, or the Data API and needs no anon/service-role keys |
| RLS | Disabled, no policies | Recommended for Data API tables; custom roles are subject to RLS if enabled without policies | Keep RLS off for now because access is only through dedicated Postgres roles and API roles are revoked; if RLS is enabled later, policies for our roles are mandatory. Security Advisor may warn "RLS disabled in public" |
| Database size | 8.4 MB (`backend_db`) + 8.4 MB (`tradex_test`); merging into one project well under 20 MB (mostly system catalog) | Free: **500 MB per project** | **Ample headroom** (>95% free). Watch JSONB snapshot payload growth (`research_context_snapshots` is insert-only and retains every revision) |
| Free plan constraints | — | 2 active projects; project **pauses after 7 days of low activity** (resume from dashboard, window 1 year); **no automatic backups**; shared CPU / 500 MB RAM; 1-day logs | Acceptable initially. Require scheduled/periodic `pg_dump` backups (procedure prepared). Mitigate pausing with regular development activity/health checks; avoid relying on Free as the only copy |
| Direct connection vs pooler | Local TCP 5432, SSL off | **Direct** `db.<ref>.supabase.co:5432` is **IPv6-only on Free** (IPv4 add-on is paid, Pro+). **Shared pooler (Supavisor)** is IPv4 on all plans: **session mode port 5432**, **transaction mode port 6543**. Host `aws-<index>-<region>.pooler.supabase.com` must be copied from Dashboard → Connect | Use the shared pooler: **session mode 5432** for migrations/admin, **transaction mode 6543** for the backend application. No IPv4 add-on needed |
| Prepared statements | psycopg 3 defaults to server-side prepare after repeated use | Supavisor transaction mode does not reliably support prepared statements | `app/db/connection.py` now sets `prepare_threshold=None` for all connections, and opens one short-lived connection per operation |
| TLS / network | `ssl=off`, loopback only | Supabase requires TLS on hosted connections | `get_database_config()` now defaults `sslmode=require` for any non-local host; outbound TCP 5432/6543 needed; URL may include `?sslmode=require` |
| Region | Local | 17 regions; **South Asia (Mumbai) `ap-south-1`** available; region is permanent once created | Choose **Mumbai (ap-south-1)** for a team in India |
| Platform features not needed | — | Auth, Storage, Edge Functions, Realtime | Do **not** enable/use them; no architecture requirement |

### 5.1 Changes made to make the schema reproducible (no schema redesign)

- `app/db/migrations/000_baseline_core_schema.sql` — faithful transcription of the six tables from `init_db.py`. Verified on a scratch database to produce **identical columns (48), constraints (61) and indexes (6)** as live `backend_db`.
- Existing `001_research_context_snapshots.sql` kept unchanged. Verified combined migrations produce **identical columns (13), constraints (22) and indexes (2)** for `research_runs` + `research_context_snapshots` as live `tradex_test`.
- `scripts/db/migrate.py` — ordered, transactional, checksum-tracked runner using `public.schema_migrations`; dry-run and adoption (`mark`) modes.
- `scripts/db/01_roles.sql`, `scripts/db/02_grants.sql` — least-privilege roles/ownership/grants; validated in a rolled-back transaction on a scratch database (permission probes passed; nothing persisted). **Applied to hosted Supabase project `wuoqplbcokhuxpexkajx` on 2026-12-24 after approval; still not applied to local databases.**
- No new tables, columns, indexes, constraints, extensions or schema names were introduced. Adding secondary indexes on FK columns is **not** part of this change (would be a schema change needing approval).

---

## 6. Risks and gaps register

| # | Risk / gap | Severity | Mitigation prepared | Status |
| --- | --- | --- | --- | --- |
| R1 | Repo not on `integration/member2-complete`; uncommitted Member 2 Phase 4A files on `master` | Medium | No branch switch, commit, reset or file edits to Member 2 files | Flagged for owner |
| R2 | Hosted runtime verification with `tradex_app` not yet run end-to-end; separate administrative verification setting not configured | Medium | Local `.env` `DATABASE_URL` now uses `tradex_app.<ref>` through the transaction pooler (port 6543, `sslmode=require`; non-secret check + user report 2026-12-24). Run default `verify_connectivity.py`, `db_test.py` and `/db-check` when hosted access is approved. Administrative checks require explicit `TRADEX_ADMIN_DATABASE_URL` (never `DATABASE_URL`). | Mitigated — runtime URL configured; hosted end-to-end/admin verification pending |
| R3 | Schema split across Python strings, Markdown and one SQL file; no migration tracking | High (was) | Baseline migration + runner + `schema_migrations` table + catalog-diff verification | **Resolved on hosted Supabase 2026-12-24** (both migrations applied, owned by `tradex_owner`, verified); local DBs untouched |
| R4 | Admin credential handling | Medium | Hosted least-privilege role model applied (6 `tradex_*` roles, ownership/grants verified); local `.env` `DATABASE_URL` now uses runtime `tradex_app`, not the provisioning admin URL; administrative verification uses separate `TRADEX_ADMIN_DATABASE_URL` only (never falls back to runtime config) and requires `tradex_owner` membership | Partially mitigated — remaining role passwords not re-verified and `TRADEX_ADMIN_DATABASE_URL` not configured |
| R5 | Supabase Free pauses after 7 days inactivity and has no automatic backups | Medium | Backup script + documented restore; schedule periodic dumps; keep activity / resume from dashboard | Prepared; operational |
| R6 | PG19 dump vs Supabase PG17/PG15 (`SET transaction_timeout`, archive version) | Medium | Use migrations for schema; data-only/CSV path for data; target PG17 (hosted is PG 17.12) | Documented |
| R7 | Zero rows now, but rows may exist at cutover | Medium | Re-run read-only row-count audit and fresh pg_dump immediately before any data transfer | No transfer needed as of 2026-12-24 (0 rows local and hosted); process step |
| R8 | Supabase Data API exposure of `public` tables | High if ignored | Revoke all from `anon`/`authenticated`/`service_role`; no anon/service-role keys distributed | **Applied and verified 2026-12-24:** API roles have zero table/column privileges; defaults for `tradex_owner` and `postgres` in `public` revoked; `storage` defaults untouched |
| R9 | `research_marketdata`/Member 3 has no tables yet; don't disturb future integration | Low | No market-data tables created; `tradex_marketdata` has no table grants until reviewed migration | By design |
| R10 | `requirements.txt` is UTF-16 LE; reading with default tooling can appear binary | Low | No change made (outside scope); note for maintainers | Flagged |
| R11 | Insert-only snapshots grow without retention policy | Low (now) | Monitor size against 500 MB; retention/archival is a future product decision | Documented |
| R12 | No secondary indexes on FK columns (`agent_findings.run_id`, `experiments(strategy_id, strategy_version)`, `deployments(...)`, `trade_outcomes.deployment_id`) | Low (0 rows) | Not changed silently; propose as reviewed migration if needed | Recommendation only |

---

## 7. Audit evidence

- Catalog inventory captured with read-only sessions (`options='-c default_transaction_read_only=on'`) from `pg_catalog`, `information_schema`, `pg_database`, `pg_roles`, `pg_auth_members`, `pg_constraint`, `pg_index`, `pg_sequence`, `pg_trigger`, `pg_policies`, `pg_default_acl`.
- Exact row counts computed with `count(*)` per table.
- Backups taken and restore-verified; see `BACKUP_AND_RESTORE.md`.
- Migration reproduction verified by catalog diff on scratch database `tradex_migration_test_*` (created and removed during verification).
- Full SQL-level inventory snapshots were used to write this document; no credentials, connection strings or password hashes are recorded here.
