# TradeX Shared PostgreSQL / Supabase Migration Report

**Report date:** 2026-12-24
**Local repository:** `C:\Users\fular\backend-project` (Windows)
**Team repository:** <https://github.com/jatinrahinj2006-boop/TradeX> — target branch **`backend-integration`**. **Do not push to `main`.**
**Hosted project identified:** Supabase project ref `wuoqplbcokhuxpexkajx` (already exists in the user's existing organization; no new project was created).

---

## 1. Status at a glance

| Phase | Scope | Status |
| --- | --- | --- |
| 1 | Repository and environment audit (code, DB usage, storage, config, Git state) | **Complete** |
| 2 | Read-only local PostgreSQL audit (`tradex_test`, `backend_db`) | **Complete** |
| 3 | Supabase PostgreSQL Free compatibility assessment | **Complete** |
| 4 | Backup and restore verification | **Complete** — backups taken outside repo, checksums matched, scratch restores verified |
| 5 | Supabase setup preparation (existing project, connection modes, env, roles, provisioning steps) | **Complete (2026-12-24)** — user confirmed Free plan, region `eu-west-1`, and pooler hosts; docs updated with confirmed facts |
| 6 | Version-controlled schema migrations and migration runner | **Applied on hosted Supabase 2026-12-24** — `000_baseline_core_schema.sql` (843 ms) and `001_research_context_snapshots.sql` (820 ms) applied; all objects owned by `tradex_owner`; local scratch verification also passed |
| 7 | Least-privilege roles, ownership, grants, Data API hardening | **Applied on hosted Supabase 2026-12-24** — six `tradex_*` roles created; ownership, runtime grants and API-role revocation verified read-only. Local databases untouched |
| 8 | Application integration (hosted `DATABASE_URL`) | **Local runtime config updated; hosted end-to-end verification pending** — ignored `.env` `DATABASE_URL` now uses `tradex_app.<ref>` through the transaction pooler (port 6543, `sslmode=require`), confirmed by a non-secret local check and user report (2026-12-24); hosted `/db-check`/app-flow verification remains pending. Administrative verification uses a separate explicit `TRADEX_ADMIN_DATABASE_URL` (not configured) |
| 9 | Connectivity, migration, permission and regression tests | **Offline suite passing (411 tests OK, 17 opt-in skipped) after runtime/admin verifier split; historical hosted read-only admin verification passed (exit 0, 2026-12-24)**. Hosted default runtime verification with `tradex_app`, `/db-check` and app-flow tests pending; hosted admin verification with explicit `TRADEX_ADMIN_DATABASE_URL` pending config |

**Hosted migration status:** hosted connectivity, schema, ownership, grants, API-role isolation and zero-row data state are **verified** on `wuoqplbcokhuxpexkajx` (PostgreSQL 17.12). The ignored local `.env` runtime `DATABASE_URL` now uses `tradex_app.<ref>` through the transaction pooler (2026-12-24). **Not yet complete:** hosted default runtime verification (`verify_connectivity.py`), `db_test.py`, `/db-check` and app-flow tests against hosted; hosted administrative verification with explicit `TRADEX_ADMIN_DATABASE_URL`; password/login status for the other four login roles (`tradex_migrator`, `tradex_research`, `tradex_marketdata`, `tradex_ro`) is not re-verified; and nothing has been landed in Git.

---

## 2. What exists (audit summary)

### 2.1 Local PostgreSQL server
- PostgreSQL **19.0** (x86_64-windows), `localhost:5432`, service `postgresql-x64-19` running, UTF-8, timezone `Asia/Calcutta`, TLS off (loopback-only `pg_hba.conf` with `scram-sha-256`).
- **`tradex_test`** (8,399 kB): `public.research_runs`, `public.research_context_snapshots`; **0 rows** in each; role `tradex_test_runner` has least-privilege grants (SELECT on both, column INSERT/UPDATE on `research_runs`, INSERT on snapshots; no DELETE/TRUNCATE/DDL). `research_context_snapshots` is insert-only.
- **`backend_db`** (8,423 kB; current `.env` target as `postgres`): `public.research_runs`, `agent_findings`, `strategy_versions`, `experiments`, `deployments`, `trade_outcomes`; **0 rows** in each; **no `research_context_snapshots` table** and no grants to non-owner roles.
- Only extension in every database: `plpgsql` 1.0. `gen_random_uuid()` is core (PostgreSQL 13+); no `pgcrypto` needed.
- No sequences, views, functions, triggers, RLS policies, comments, event triggers or default privileges.

### 2.2 Repository usage
- Raw `psycopg` 3.3.11 with parameterized SQL; **no ORM**, no migration framework, no connection pool, no SQLite/DuckDB/CSV/Parquet storage.
- Only runtime DB code: research run/snapshot repositories, `app/db/connection.py`, `db_test.py`, health check `/db-check`.
- Member 2 research agents (uncommitted Phase 4A work) are in-memory; they do not write to the DB.
- Member 3 market-data pipeline and Member 1 backtesting/frontend are **not present** in this working tree; no market-data tables exist.
- Schema was split across `app/db/init_db.py` (6 tables as Python DDL strings), `TEST_DATABASE.md` (duplicated DDL/grants), one manual SQL file (`001_research_context_snapshots.sql`), and two live databases with different table sets.

### 2.3 Supabase project / network facts (confirmed 2026-12-24)
- Existing project ref: **`wuoqplbcokhuxpexkajx`**; dashboard direct connection parameters: host `db.wuoqplbcokhuxpexkajx.supabase.co`, port `5432`, database `postgres`, user `postgres`.
- DNS for the direct host returned an **IPv6 (`AAAA`) address only**. TCP connection to that IPv6 address on port 5432 failed from this workstation. Free plan has no IPv4 add-on for direct connections, so the **shared pooler (Supavisor) must be used**:
  - session mode `5432` for admin/`psql` and migrations;
  - transaction mode `6543` for the backend runtime.
- User confirmed the project is on the **Free** plan and is in region **`eu-west-1`**. Dashboard → Connect shows pooler host **`aws-1-eu-west-1.pooler.supabase.com`** for both modes (session `5432`, transaction `6543`); both were reachable from this workstation. Pooler usernames include the project ref (`postgres.<ref>` or `<role>.<ref>`).
- Hosted server: **PostgreSQL 17.12** (`aarch64-unknown-linux-gnu`), UTF-8, UTC. Before provisioning, read-only catalog inspection found `public` empty (0 relations, 0 functions), only Supabase default extensions (`plpgsql`, `pgcrypto`, `uuid-ossp`, `pg_stat_statements`, `supabase_vault`), no `tradex_*` roles, and existing API roles `anon`, `authenticated`, `service_role`. `postgres` has CREATEROLE (not superuser).
- **Hosted default-privilege risk:** Supabase's defaults granted `anon`/`authenticated`/`service_role` broad table privileges on objects created directly by `postgres`/`supabase_admin`. The migration runner enters `tradex_owner` (`SET LOCAL ROLE tradex_owner`) for all DDL, and `02_grants.sql` revokes API-role defaults for `tradex_owner` and `postgres` in `public` (verified after provisioning; `storage` schema defaults are Supabase-internal and untouched).

---

## 3. What was missing before this work

1. **No reproducible schema:** 5 of 7 tables existed only as Python strings in `init_db.py`; no migration history table, no runner, no checksums, no ordering guarantees.
2. **Two divergent local databases:** `backend_db` (6 tables, no snapshots, `.env` target as superuser) vs `tradex_test` (2 tables, least-privilege runner role). Running snapshot code against current `.env` target would fail.
3. **No hosted configuration support:** `app/core/config.py` supported only `DB_*` settings; no `DATABASE_URL`, no TLS default for hosted hosts, no pooler safety for prepared statements.
4. **No role/grant baseline for a shared hosted environment:** no owner/migrator/app/research/market-data/read-only role model, no Data API revocation script.
5. **No verified backup/restore procedure** for the local databases.
6. **No database documentation** under `docs/database/`.
7. **No tests** for `DATABASE_URL` parsing/TLS, migration immutability, grant boundaries or scratch migration application.
8. **No Supabase project linkage on this machine** (no CLI, no `SUPABASE_*` token, no `.supabase`), so project existence was confirmed only from the connection details supplied by the user.

---

## 4. What was prepared (file inventory)

### 4.1 Code changes
| File | Change |
| --- | --- |
| `app/core/config.py` | `DATABASE_URL` now takes precedence over `DB_*`; `DB_*` still works as local fallback. Parses `postgresql://` / `postgres://` URLs (host, port, dbname, percent-decoded user/password), validates port 1–65535, allows only `sslmode`, `sslrootcert`, `channel_binding` parameters, defaults `sslmode=require` for any non-local host. Errors never echo setting values. `get_admin_database_config()` reads **only** `TRADEX_ADMIN_DATABASE_URL` for administrative verification, with no fallback to `DATABASE_URL`/`DB_*`; runtime `get_database_config()` behavior is unchanged. `validate_trading_settings()` unchanged. |
| `app/db/connection.py` | `get_connection()` passes the shared config to `psycopg.connect` with `connect_timeout=5`, `prepare_threshold=None` (transaction-pooler safe), `application_name="tradex-backend"`. `check_database()` still runs `SELECT current_database();` and raises sanitized `DatabaseUnavailable`. |

No repository/service/API/frontend contract was changed.

### 4.2 Version-controlled migrations and tools
| File | Purpose |
| --- | --- |
| `app/db/migrations/000_baseline_core_schema.sql` | Baseline DDL for the 6 tables from `init_db.py` (exact columns, types, defaults, PKs, FKs, CHECKs, `ON DELETE RESTRICT`); no extensions, no schema redesign, no `IF NOT EXISTS`. |
| `app/db/migrations/001_research_context_snapshots.sql` | Existing snapshot migration, **unchanged**. |
| `scripts/db/migrate.py` | Ordered, one-transaction-per-file migration runner using `public.schema_migrations` (version, SHA-256 checksum, applied_at/by, execution_ms), advisory transaction lock, checksum-mismatch detection, idempotent skip, `status`, `apply --dry-run`, `apply`, `mark --confirm` (refuses without `--confirm`); uses `SET LOCAL ROLE tradex_owner` when the login is a member. Prints no passwords. |
| `scripts/db/01_roles.sql` | Idempotent creation of `tradex_owner` (NOLOGIN), `tradex_migrator`, `tradex_app`, `tradex_research`, `tradex_marketdata`, `tradex_ro` with least-privilege attributes; no passwords in file; grants owner membership to migrator/postgres; `tradex_ro` default read-only; CONNECT/USAGE grants. |
| `scripts/db/02_grants.sql` | Transfers TradeX table ownership to `tradex_owner`; revokes all from `PUBLIC` and runtime roles; revokes all (and default privileges) from Supabase API roles `anon`/`authenticated`/`service_role` when present; grants exact runtime operations (`research_runs` SELECT, column INSERT on 4 cols, column UPDATE on 2 cols; snapshots SELECT+INSERT) to `tradex_app` and `tradex_research`; no DELETE/TRUNCATE/DDL; `tradex_ro` SELECT; future owner-created tables SELECT for `tradex_ro`; `tradex_marketdata` USAGE only. |
| `scripts/db/backup.ps1` | Timestamped `pg_dump --format=custom --compress=6 --no-password` outside the repo; refuses repo paths and overwrites; password via `PGPASSWORD` from process env or ignored local `.env` only when host/port/user match; writes `.sha256`; removes partial file on failure. |
| `scripts/db/verify_connectivity.py` | Read-only verification in two modes using `SET TRANSACTION READ ONLY`, `prepare_threshold=None`, never printing URL/host/password. **Default runtime mode** uses `DATABASE_URL`/`DB_*`, checks connectivity and only `research_runs` + `research_context_snapshots` (presence/row counts), and never reads `schema_migrations`, counts the five baseline-only tables or checks grants. **`--admin` mode** (aliases `--all`/`--grants`) uses `TRADEX_ADMIN_DATABASE_URL` exclusively (exit 2, no connection when absent/blank/invalid), verifies catalog membership in `tradex_owner` (fail closed, exit 2), and checks all 7 tables, `schema_migrations` versions and runtime role grants. |
| `.env.example` | Placeholder-only templates for local `DB_*`, `DATABASE_URL` (transaction pooler, session pooler, direct), separate `TRADEX_ADMIN_DATABASE_URL` for administrative verification only, trading safety flags. No real credentials. |
| `.gitignore` | Added `backups/`, `*.dump`, `*.backup`, `*.sql.gz`, `*.dump.gz`, `*.pgpass`, `.env.*` with `!.env.example`; existing ignores kept. `.env` remains ignored and untracked. |

### 4.3 Tests
| File | Coverage |
| --- | --- |
| `tests/test_database_config.py` | `DB_*` fallback preserved; remote TLS default; `DATABASE_URL` precedence, decoding, default port; invalid URLs never echo values; connection kwargs (`connect_timeout`, `prepare_threshold=None`, `application_name`); `/db-check` 503 sanitization with bad URL and driver failure. Also covers `get_admin_database_config()`: explicit `TRADEX_ADMIN_DATABASE_URL` required, blank/unset never falls back to `DATABASE_URL`/`DB_*`, separate parsing/TLS, invalid admin URLs never echo values. |
| `tests/test_database_verify_connectivity.py` | Offline mocked-connection tests for the verifier split: default runtime success with restricted `tradex_app` permissions (queries only the two core tables, never `schema_migrations`/inaccessible baseline tables/grants), missing core-table failure, runtime ignores a configured admin setting, admin mode refuses without explicit config for `--admin`/`--all`/`--grants` (exit 2, no connection, no secret leak), invalid admin URL refusal, `tradex_owner` catalog membership guard fail-closed cases, full admin checks with explicit config (all 7 tables, migration versions, grants, read-only SQL), and legacy aliases using the admin connection. |
| `tests/test_database_migrations.py` | Migration ordering/immutability; baseline completeness/non-destructiveness; snapshot PK/FK/CHECKs kept; checksums stable; unconfirmed `mark` refused; no secret leaks; role/grants SQL least-privilege assertions; backup script non-overwrite/secret-safety assertions; `.gitignore`/`.env.example` placeholder checks; `verify_connectivity.py` read-only/no-value-leak checks. |
| `tests/test_database_integration.py` | Opt-in only. (a) `TRADEX_TEST_POSTGRES=1` + `TEST_DB_*` (`tradex_test` as `tradex_test_runner`): identity, allowed CRUD inside forced rollback, permission boundaries (CREATE/DELETE/TRUNCATE/DROP/column restrictions), CHECK/FK integrity, forced rollback, sanitized connection error. (b) `TRADEX_TEST_MIGRATION_URL` for an empty scratch DB whose name starts with `tradex_migration_test`: applies migrations, checks all 8 tables/6 FKs/tracking versions, idempotent re-apply, dry-run, status. |

### 4.4 Documentation
- `docs/database/EXISTING_DATABASE_AUDIT.md` — full inventory of server, databases, roles, schemas, tables/columns/constraints/indexes/grants, repo/env audit, Supabase compatibility matrix, risk register.
- `docs/database/BACKUP_AND_RESTORE.md` — backup procedure, verification, restore drill, PG19→PG17/15 cross-version caveats, retention recommendations.
- `docs/database/SUPABASE_SETUP.md` — existing project details, IPv6 direct vs shared pooler, env configuration, one-time provisioning commands, verification, Free-plan caveats, troubleshooting.
- `docs/database/TEAM_ACCESS_AND_SECURITY.md` — role matrix, per-member credential ownership, secret-handling rules, onboarding/offboarding, rotation, incident response, hosted security checklist.
- `docs/database/MIGRATION_REPORT.md` — this report.

---

## 5. Verification evidence (all non-destructive)

### 5.1 Backups (outside repository)
| Database | File | Size | SHA-256 |
| --- | --- | --- | --- |
| `tradex_test` | `C:\Users\fular\TradeX\backups\database\tradex_test_20261224_094300.dump` (+ `.sha256`) | 8,401 bytes | `11eb71265b347e8950ecf981c68ecb28cc3ab00f3813f821056d268aadd97aea` |
| `backend_db` | `C:\Users\fular\TradeX\backups\database\backend_db_20261224_094303.dump` (+ `.sha256`) | 12,980 bytes | `a6407770c4b907e5dd3c177fd337d90c01df58ee8df202a6afab3c3473c89dbe` |

- Checksums matched (verified via `Get-FileHash`).
- `pg_restore --list` succeeded (25 TOC entries for `tradex_test`; archive version 1.16; PG 19.0).
- Scratch restore drill (temporary `tradex_restore_verify_*` databases on `localhost`, created from `template0`, dropped after):
  - `tradex_test` → restore exit 0 (single transaction, owners+ACLs): 2 tables, 22 constraints, 0 rows each, `tradex_test_runner` SELECT grants present.
  - `backend_db` → restore exit 0: 6 tables, 61 constraints, 0 rows each.
- After cleanup, databases were again only `backend_db`, `tradex_test`, `postgres` (plus templates); original row counts re-read as all 0.
- No restore was performed over the original databases.

### 5.2 Migrations
- Fresh scratch DB `tradex_migration_test_*` (created/dropped for verification):
  - `status` → tracking absent, both files pending, exit 0.
  - `apply --dry-run` → pending, nothing executed, exit 0.
  - `apply` → applied `000_baseline_core_schema.sql` (104 ms) and `001_research_context_snapshots.sql` (17 ms), exit 0.
  - second `apply` → both skipped (already applied), exit 0.
  - `status` → both applied, exit 0.
  - Scratch DB tables: 7 TradeX tables + `schema_migrations`; all 6 expected foreign keys present; tracking checksums recorded.
- Opt-in `ScratchMigrationTests` executed against separate guarded scratch DB: **ok** (exit 0). Re-run after the tracking-ownership refinement: **ok**.
- Catalog diff on scratch DB after `migrate.py apply`:
  - vs live `backend_db` (6 baseline tables): columns **48/48 identical**, constraints **61/61 identical**, indexes **6/6 identical**.
  - vs live `tradex_test` (`research_runs` + `research_context_snapshots`): columns **13/13 identical**, constraints **22/22 identical**, indexes **2/2 identical**.
- No migration was applied to local `tradex_test` or `backend_db`.

### 5.3 Roles and grants
- `01_roles.sql` + `02_grants.sql` were executed as part of a **single transaction that was rolled back** on a scratch DB that had migrations applied.
- Permission probes passed:
  - `tradex_app`: INSERT/UPDATE `research_runs`, INSERT snapshot succeeded; DELETE, TRUNCATE, column UPDATE of `objective`, CREATE TABLE, reading `agent_findings`, reading `schema_migrations` all denied with `insufficient_privilege`.
  - `tradex_research`: INSERT/UPDATE run and INSERT snapshot succeeded; DELETE snapshot and CREATE TABLE denied.
  - `tradex_marketdata`: reading or inserting `research_runs` denied.
  - `tradex_ro`: SELECT on `research_runs`, `agent_findings`, `schema_migrations` succeeded; INSERT and DELETE denied.
  - `tradex_migrator`: inherited `tradex_owner`; CREATE/DROP test table succeeded.
- After rollback: no `tradex_*` roles persisted on the local cluster (only pre-existing `tradex_test_runner`); table owners remained `postgres`; no probe tables remained; scratch DB dropped.

### 5.4 Test suite
- After the runtime/admin verifier split (2026-12-24, offline only): database-focused modules **41 tests ran, OK (7 opt-in integration tests skipped)** (`unittest_exit=0`).
- Full offline test suite after the split: **411 tests ran, OK (17 skipped)** — the 17 skipped are the opt-in PostgreSQL/migration/live-test classes, not failures. The pre-existing suite continues to pass.
- Earlier baseline before the verifier split: 30 database-focused tests and 400 total tests (OK, 7/17 skipped respectively).
- `scripts/db/verify_connectivity.py` was previously executed read-only against local `tradex_test` (via temporary `DATABASE_URL` env) before the mode split: connected as `postgres` to `tradex_test`, PostgreSQL 19.0, both core tables present, 0 rows each, `schema_migrations` absent, exit 0. During the verifier-split implementation no database connection (hosted or local) was made; runtime/admin behavior is covered by mocked connection tests.
- `TEST_DB_PASSWORD` is not available locally, so the `TRADEX_TEST_POSTGRES=1` permission-boundary class could not be run against `tradex_test` (privilege boundaries were instead proven in the rolled-back transaction above). `TRADEX_TEST_MIGRATION_URL` scratch test was run separately and passed.

### 5.5 Safety confirmation
- **Local databases untouched:** no existing local database was deleted, reset, overwritten, migrated, or had data/roles changed. No `DROP`, `TRUNCATE`, `DELETE`, `ALTER TABLE` or destructive statement was executed against `tradex_test` or `backend_db`. Local `tradex_test_runner` role remains; no `tradex_*` roles were added locally.
- **Hosted actions were approval-gated and completed 2026-12-24:** after the user confirmed the Free plan, region `eu-west-1`, working admin session-pooler connection, and explicitly approved provisioning, the assistant ran `01_roles.sql`, applied the two migrations, and ran `02_grants.sql` on project `wuoqplbcokhuxpexkajx`. No other hosted project objects, schemas or Supabase-internal defaults were altered; no data was uploaded; no project was created; no paid add-on was enabled.
- **No secrets exposed:** no password or secret was printed, committed, or requested in chat. `.env` remains ignored (`git check-ignore -v .env` → `.gitignore:2:.env`); `.env.example` contains placeholders only; docs contain no secrets. During provisioning the admin session-pooler URL was only in the ignored local `.env`; as of 2026-12-24 the ignored `.env` `DATABASE_URL` uses the `tradex_app` runtime role through the transaction pooler (non-secret check; values never printed) and `TRADEX_ADMIN_DATABASE_URL` is unset.

### 5.6 Hosted provisioning and verification evidence (2026-12-24)

Approval context: user confirmed **Free plan**, region **`eu-west-1`**, session pooler host `aws-1-eu-west-1.pooler.supabase.com` port `5432`, transaction pooler host `aws-1-eu-west-1.pooler.supabase.com` port `6543`, and explicitly approved the three provisioning steps. The admin session-pooler credentials were already configured by the user in ignored `.env`; the working password was never displayed.

#### Provisioning steps
| Step | Command / actor | Result |
| --- | --- | --- |
| Pre-check | Admin read-only catalog inspection + `migrate.py status` | PostgreSQL 17.12; `public` empty; tracking absent; both migrations pending |
| 1. Roles | `psql` as `postgres.wuoqplbcokhuxpexkajx` (session pooler, 5432) with `-v ON_ERROR_STOP=1 -1 -f scripts/db/01_roles.sql` | Exit 0; six `tradex_*` roles created (no passwords in SQL) |
| 2. Migrations | `python scripts/db/migrate.py` (`status` → `apply --dry-run` → `apply` → `status`) using the admin session-pooler `.env` URL | `000_baseline_core_schema.sql` applied (843 ms); `001_research_context_snapshots.sql` applied (820 ms); re-run status both applied. Runner entered `SET LOCAL ROLE tradex_owner`; `schema_migrations.applied_by = tradex_owner` for both rows. *(Run via admin login because `tradex_migrator` password was not yet set; future migrations should use `tradex_migrator.<ref>` once set.)* |
| 3. Ownership/grants | `psql` as admin with `-v ON_ERROR_STOP=1 -q -f scripts/db/02_grants.sql` | Exit 0 |
| 4. Read-only verification | `verify_connectivity.py --all --grants` (pre-split CLI; now equivalent to `--admin` with `TRADEX_ADMIN_DATABASE_URL` explicitly configured) | Exit 0 (output below) |
| 5. Deep read-only audit | Ownership, table/column privileges, role attributes, default privileges, catalog parity | All checks passed (details below) |

#### Historical `verify_connectivity.py --all --grants` output (exit 0, pre-split CLI)
```text
Connected: database=postgres user=postgres
Server: PostgreSQL 17.12 on aarch64-unknown-linux-gnu
Required tables:
  present  public.research_runs rows=0
  present  public.agent_findings rows=0
  present  public.strategy_versions rows=0
  present  public.experiments rows=0
  present  public.deployments rows=0
  present  public.trade_outcomes rows=0
  present  public.research_context_snapshots rows=0
Migration tracking (schema_migrations): present
  applied  000_baseline_core_schema.sql
  applied  001_research_context_snapshots.sql
Runtime role grants:
  tradex_app: select, insert, update on research_runs
  tradex_research: select, insert, update on research_runs
  tradex_marketdata: none on research_runs
  tradex_ro: select on research_runs
```
*(Output above is from the final re-run after a display-only deduplication fix in `verify_connectivity.py`; the initial run before the fix showed the same seven tables with `research_runs` listed twice, exit 0. Under the current split CLI, `--all` and `--grants` are administrative aliases for `--admin` and require explicit `TRADEX_ADMIN_DATABASE_URL`; default mode is runtime-only — core two tables only, never `schema_migrations`.)*

#### Ownership, row counts, grants and security audit
- **Ownership:** all 8 relations (`research_runs`, `research_context_snapshots`, `agent_findings`, `strategy_versions`, `experiments`, `deployments`, `trade_outcomes`, `schema_migrations`) are owned by `tradex_owner`.
- **Rows:** all 7 TradeX tables have **0 rows**; `schema_migrations` has 2 rows (`applied_by = tradex_owner`, execution 843 ms / 820 ms).
- **`tradex_app` / `tradex_research`:** `research_runs` — SELECT on all columns; INSERT on `objective`, `universe`, `timeframe`, `status`; UPDATE on `status`, `context_version` (column-level grants; no table-level INSERT/UPDATE/DELETE/TRUNCATE/REFERENCES/TRIGGER/MAINTAIN); `research_context_snapshots` — SELECT + INSERT; no privileges on the other 5 tables; cannot read `schema_migrations`.
- **`tradex_marketdata`:** no table privileges (schema USAGE only).
- **`tradex_ro`:** SELECT on the 7 TradeX tables and `schema_migrations`; `default_transaction_read_only = on`.
- **API roles (`anon`, `authenticated`, `service_role`):** zero table and zero column privileges; `information_schema.role_table_grants` for `public` returned `[]`; none appear in any TradeX relation ACL; `PUBLIC` appears in no TradeX relation ACL. API roles retain schema USAGE on `public` (Supabase default; no object access).
- **Role attributes:** none of the `tradex_*` roles has superuser, createrole, createdb or bypassrls; `tradex_owner` is NOLOGIN NOINHERIT; `tradex_migrator`, `tradex_app`, `tradex_research`, `tradex_marketdata` are LOGIN INHERIT; `tradex_ro` LOGIN INHERIT with `default_transaction_read_only=on`. `tradex_owner` members: `postgres` (admin/owner membership) and `tradex_migrator` (inherit/set).
- **Default privileges:** `tradex_owner` in `public` grants future tables SELECT to `tradex_ro`; `postgres` in `public` no longer grants API roles any table/sequence/function privileges (only `postgres` itself). `storage` schema defaults remain Supabase-internal and were not modified.
- **Non-table objects:** no views, sequences, materialized views or functions in `public` beyond the migration tables (no new functions/views).
- **Catalog parity (read-only diff against local):**
  - 6 baseline tables vs local `backend_db`: columns **48/48 identical**, PK/FK/CHECK/UNIQUE constraints **20/20 identical**, indexes **6/6 identical**.
  - `research_runs` + `research_context_snapshots` vs local `tradex_test`: columns **13/13 identical**, constraints **9/9 identical**, indexes **2/2 identical**.
  - Hosted PK = 8, FK = 6, CHECK = 15.
- **Transaction pooler:** port `6543` on `aws-1-eu-west-1.pooler.supabase.com` was reachable in a read-only check as admin (PostgreSQL 17.12). The ignored local `.env` now uses `tradex_app.<ref>` through port `6543` (user-confirmed 2026-12-24 and verified by non-secret local inspection: pooler host format, `tradex_app`, port 6543, `sslmode=require`); a hosted connection with that runtime URL was not re-run during this verifier implementation.
- **Passwords:** at provisioning time (2026-12-24) none of the `tradex_*` login roles had passwords; the user has since configured `tradex_app` in the local `.env` and reported runtime permission errors consistent with its restricted grants. Login/password state for `tradex_migrator`, `tradex_research`, `tradex_marketdata` and `tradex_ro` has **not** been re-verified here. Setting/rotating them interactively via admin `psql` `\password` remains a user/admin step.
- **Post-provisioning tests (historical):** full offline suite **400 tests OK (17 opt-in skipped)**; database test modules **30 tests OK (7 skipped)** (`unittest_exit=0`). After the verifier split (below): **411 tests OK (17 skipped)**; database modules **41 tests OK (7 skipped)**. `TRADEX_TEST_POSTGRES=1` remains skipped (no `TEST_DB_PASSWORD`); `TRADEX_TEST_MIGRATION_URL` scratch test passed earlier and is unaffected.

### 5.7 Verifier runtime/admin separation (2026-12-24, offline implementation)

The previous verifier read `schema_migrations` and counted all baseline tables, which fails by design for `tradex_app` (no access to `schema_migrations` or the five baseline-only tables) and risked running grant checks on a runtime login. Changes:

- `app/core/config.py`: added `get_admin_database_config()`, reading **only** `TRADEX_ADMIN_DATABASE_URL`; missing/blank raises a sanitized `ConfigurationError` naming the variable and never falls back to `DATABASE_URL`/`DB_*`. Runtime `get_database_config()` unchanged.
- `scripts/db/verify_connectivity.py`:
  - Default **runtime** mode: uses `get_database_config()` (existing `tradex_app` transaction-pooler `.env`), `SET TRANSACTION READ ONLY`, checks connectivity/server identity and only `research_runs` + `research_context_snapshots` (presence/row counts). It never reads `schema_migrations`, never counts the five baseline-only tables, and never checks roles/grants. Exit `0` success, `1` missing/denied table or DB error, `2` runtime config error.
  - **`--admin`** mode: uses `TRADEX_ADMIN_DATABASE_URL` exclusively; refuses with exit `2` and no connection when unset/blank/invalid; verifies catalog membership in `tradex_owner` via `pg_has_role(current_user, rolname, 'MEMBER')` (missing role or false membership = fail closed, exit `2`, sanitized message); then read-only checks all 7 tables, `schema_migrations` versions and runtime role grants on `research_runs`. `--all` and `--grants` are accepted backward-compatible administrative aliases.
  - Both modes remain read-only (`SET TRANSACTION READ ONLY`, `prepare_threshold=None`) and do not print URLs/hosts/passwords/credentials. No database grants, roles, schema, migrations or contents were modified, and `.env` was not edited.
- `.env.example` documents `TRADEX_ADMIN_DATABASE_URL` as placeholder-only and explicitly administrative-only.
- Docs updated: `SUPABASE_SETUP.md`, `TEAM_ACCESS_AND_SECURITY.md`, this report.
- Tests added: `tests/test_database_verify_connectivity.py` (8 mocked-connection tests) and 3 admin-config tests in `tests/test_database_config.py`, plus existing verifier static checks retained. Results: database modules **41 tests OK (7 skipped)**; full offline suite **411 tests OK (17 skipped)**. No hosted/local DB connections were made for this verification pass.
- **Remaining manual steps:** configure `TRADEX_ADMIN_DATABASE_URL` explicitly (ignored `.env` or process env, `tradex_migrator.<ref>` session-pooler preferred or `postgres.<ref>`) only when administrative verification is needed; run default `verify_connectivity.py` with the current runtime `.env` and hosted `/db-check` when hosted connections are approved. **Hosted administrative verification still requires an explicit admin connection setting**; it is not configured in `.env` as of 2026-12-24 and `--admin`/`--all`/`--grants` will refuse to run until it is.

---

## 6. What is still missing / pending

| Item | Reason / status | Owner / next action |
| --- | --- | --- |
| **Set/verify remaining role passwords** | `tradex_app` is configured in the local ignored `.env` and user-confirmed (2026-12-24). `tradex_migrator`, `tradex_research`, `tradex_marketdata`, `tradex_ro` were created without passwords; their current login state is not re-verified here | User/admin interactively via `psql` → `\password <role>` (host `aws-1-eu-west-1.pooler.supabase.com`, port 5432, user `postgres.wuoqplbcokhuxpexkajx`). Store in team password manager; never share in chat/files. |
| Hosted runtime verification with `tradex_app` | Local `.env` `DATABASE_URL` now uses `tradex_app.<ref>` through the transaction pooler (port 6543, `sslmode=require`; non-secret check + user report). Hosted default `verify_connectivity.py`, `db_test.py` and `/db-check` have not been run in this pass (hosted connections were prohibited) | When hosted access is approved, run `python scripts/db/verify_connectivity.py` (default runtime mode: connectivity + core two tables only), `python db_test.py`, and check `GET /db-check` |
| Administrative verification configuration (`TRADEX_ADMIN_DATABASE_URL`) | **Not configured** as of 2026-12-24. `verify_connectivity.py --admin` (and aliases `--all`/`--grants`) exits 2 without it, never falls back to `DATABASE_URL`/`DB_*`, and requires the connected role to be a catalog member of `tradex_owner` | Database admin sets `TRADEX_ADMIN_DATABASE_URL` in ignored `.env` or a one-command process env (`tradex_migrator.<ref>` session pooler preferred, or `postgres.<ref>`) only when running admin checks; then run `verify_connectivity.py --admin`. Hosted administrative verification still requires this explicit setting. |
| Hosted `/db-check` + app-flow tests | Local runtime URL is configured; end-to-end hosted runtime checks remain pending and require an approved hosted connection | Run after approval; no hosted connection was made while implementing the verifier split |
| Data transfer | Local `tradex_test`/`backend_db` have 0 rows and hosted TradeX tables have 0 rows | No transfer needed today; re-check counts immediately before cutover |
| `TRADEX_TEST_POSTGRES=1` live permission test on local `tradex_test` | `TEST_DB_PASSWORD` for `tradex_test_runner` not available | Optional; provide via env if desired |
| Optional Supabase dashboard checks | Org member list/MFA, optional Data API disable, RLS Security Advisor warning accepted risk, backup schedule (Free plan has no automatic backups) | User in dashboard; no data exists yet to back up |
| Git integration to `backend-integration` | Local repo is standalone on `master` with no remote and mixed uncommitted work; remote branch currently has only a 15-byte `README.md` | User approval on approach (see §8); **never push/merge to `main`** |

---

## 7. Approval status

- [x] **A. Project confirmation:** user confirmed project `wuoqplbcokhuxpexkajx`, existing organization, **Free** plan, region **`eu-west-1`**, and no conflicting existing TradeX tables/data (2026-12-24).
- [x] **B. Pooler host:** user confirmed session pooler `aws-1-eu-west-1.pooler.supabase.com:5432` and transaction pooler `aws-1-eu-west-1.pooler.supabase.com:6543` (2026-12-24).
- [x] **C. Credentials configured securely:** during provisioning the admin session-pooler URL was configured by the user only in ignored `.env`; as of 2026-12-24 ignored `.env` `DATABASE_URL` now uses `tradex_app.<ref>` via the transaction pooler (port 6543, `sslmode=require`) and `TRADEX_ADMIN_DATABASE_URL` is unset. Passwords were never printed or shared.
- [x] **D. Hosted provisioning approval:** user explicitly approved; assistant ran `01_roles.sql`, applied both migrations, and ran `02_grants.sql` on `wuoqplbcokhuxpexkajx` (2026-12-24). **Remaining sub-step:** `tradex_app` is configured in the local `.env`; database admin sets/verifies the remaining login-role passwords (`tradex_migrator`, `tradex_research`, `tradex_marketdata`, `tradex_ro`) interactively via `psql` `\password` (never in chat/files).
- [ ] **E. Hosted runtime verification approval:** local ignored `.env` runtime URL is already switched to `tradex_app.<ref>` transaction pooler; permission to run default `verify_connectivity.py` (runtime mode), `db_test.py`, `/db-check` and app-flow checks against hosted is pending (no hosted connection was made during this task). Local `DB_*` fallback remains. Administrative verification separately needs explicit `TRADEX_ADMIN_DATABASE_URL` (not configured).
- [ ] **F. Git handling approval:** how the changes should reach `backend-integration` (see §8). No push to `main` under any circumstances. Not yet granted.

---

## 8. Git / branch situation (important)

Read-only checks performed (`git ls-remote --heads` and GitHub tree API); no fetch, remote add, branch switch, commit, merge, reset or push was performed.

- Local working repository `C:\Users\fular\backend-project`: branch **`master`**, HEAD `ed5d19d` ("Complete TradeX Phase 3C.9 research data acquisition orchestration"), **no remotes configured**, no tags/stashes. It contains the full backend history and this work as uncommitted changes.
- Local uncommitted work **pre-existing and preserved untouched** (Member 2 Phase 4A):
  - modified: `README.md`
  - untracked: `.vscode/`, `app/agents/{base,evidence,registry,validation}.py`, `app/schemas/agents.py`, `app/services/research_agent_service.py`, `tests/test_agent_contracts.py`, `tests/test_agent_registry.py`, `tests/test_research_agent_service.py`
- Uncommitted changes made for this database task:
  - modified: `.gitignore`, `app/core/config.py`, `app/db/connection.py`
  - new: `.env.example`, `app/db/migrations/000_baseline_core_schema.sql`, `docs/database/*` (5 docs), `scripts/db/{migrate.py,verify_connectivity.py,backup.ps1,01_roles.sql,02_grants.sql}`, `tests/{test_database_config.py,test_database_migrations.py,test_database_integration.py,test_database_verify_connectivity.py}`
- Remote repository `https://github.com/jatinrahinj2006-boop/TradeX` (observed branches):
  - `backend-integration` = `a77f62c8...` — tree contains only a 15-byte `README.md`
  - `main` = `a77f62c8...` — same commit as `backend-integration`
  - `integration/member2-complete` = `20c4e5e1...`
  - also `ai-agents` (`7f594ee0...`), `backtesting-ui` (`1e7e12e5...`)
- Therefore the local backend history and this work are **not on the remote `backend-integration` branch yet**. Bringing them together is a non-trivial Git integration (remote branch has unrelated/empty-root content vs local standalone history) and involves uncommitted Member 2 work.
- **Agreed constraint:** code for this part goes to **`backend-integration` only; never push to `main`.** Before any Git action, explicit approval is needed on the approach (e.g., create a local branch from `backend-integration`, add the backend files in a commit scoped to this task only, keeping Member 2's unrelated uncommitted files out unless instructed; then push only to `backend-integration`). Until then, everything remains safely in the local working tree.

---

## 9. Exact next steps

### For the user/admin (no secrets in chat)
1. **Set/verify remaining role passwords** interactively as admin through the session pooler (`tradex_app` is already configured in the local ignored `.env`). Run:
   ```powershell
   & "C:\Program Files\PostgreSQL\19\bin\psql.exe" -h aws-1-eu-west-1.pooler.supabase.com -p 5432 -U postgres.wuoqplbcokhuxpexkajx -d postgres -W -X
   ```
   then at the `postgres=>` prompt (for roles whose passwords are not set yet):
   ```text
   \password tradex_migrator
   \password tradex_research
   \password tradex_marketdata
   \password tradex_ro
   \quit
   ```
   Generate long random passwords with a password manager; store them in the team password manager according to `TEAM_ACCESS_AND_SECURITY.md`. Do not paste passwords into chat, `.env.example`, docs or Git. `psql -W` prompts for the admin password without echoing it.
2. **Runtime `.env` is already switched** to `tradex_app.wuoqplbcokhuxpexkajx` via the transaction pooler on `aws-1-eu-west-1.pooler.supabase.com:6543` with `?sslmode=require`; local `DB_*` remains as fallback. Never put an admin/`postgres`/`tradex_migrator` URL into `DATABASE_URL`.
3. **Administrative verification setting (optional, only when needed):** set `TRADEX_ADMIN_DATABASE_URL` in the ignored `.env` or a one-command process env to `tradex_migrator.<ref>` (preferred once its password is set) or `postgres.<ref>` via the **session pooler** port `5432`. It is read only by `verify_connectivity.py --admin` (aliases `--all`/`--grants`), never falls back to `DATABASE_URL`/`DB_*`, and requires the connected role to be a catalog member of `tradex_owner` (otherwise exit 2). Leave it empty unless running admin checks.
4. **Reply to approve item E** for hosted runtime verification (default `verify_connectivity.py` + `db_test.py` + `/db-check` + safe app-flow checks) and approve item **F** for the Git approach. Never approve a push to `main`.
5. Optional dashboard checks: confirm org membership/MFA, decide whether to disable the unused Data API, accept/document the RLS Security Advisor warning, and plan a backup schedule before real data exists.

### Then the assistant will (after approval)
1. Run read-only **runtime** verification with `python scripts/db/verify_connectivity.py` using the runtime `.env` (transaction pooler `tradex_app.<ref>`, port `6543`; no secret printed). Default mode checks connectivity and only `research_runs` + `research_context_snapshots`; it never reads `schema_migrations`, never counts the five baseline-only tables, and never checks grants. Runtime mode works with `tradex_app`'s restricted grants.
2. If administrative verification is also approved and `TRADEX_ADMIN_DATABASE_URL` is configured explicitly, run `python scripts/db/verify_connectivity.py --admin` for the full read-only admin suite (all 7 tables, `schema_migrations` versions, runtime role grants, `tradex_owner` membership guard). `--all`/`--grants` are admin-only aliases; do not expect them to use runtime `.env`.
3. Run the offline suite and hosted application checks (`db_test.py`, `GET /db-check`, and a safe research-run create/read flow if appropriate) against the hosted runtime; verify local `DB_*` fallback still works when `DATABASE_URL` is empty.
4. Update this report to mark hosted runtime app verification complete only after those checks pass; keep local PostgreSQL and its backups untouched.
5. For Git, land only the database-task files on `backend-integration` using the approved approach, keeping Member 2's pre-existing uncommitted work out unless instructed, and never pushing to `main`.

### Already completed (2026-12-24)
- Read-only hosted baseline check; `01_roles.sql`; migrations `000`/`001` applied; `02_grants.sql`; historical read-only admin verification (`verify_connectivity.py --all --grants` exit 0; API-role query zero rows; ownership/all grants/catalog parity audited). Details in §5.6.
- Verifier runtime/admin split (offline implementation): `get_admin_database_config()` (`TRADEX_ADMIN_DATABASE_URL` only, no fallback), default runtime verifier limited to the two core tables and never reading `schema_migrations`, `--admin`/`--all`/`--grants` administrative mode with catalog `tradex_owner` membership guard, `.env.example`/docs updates, and 11 new offline tests. Results: database modules 41 tests OK (7 skipped); full suite 411 tests OK (17 skipped). Details in §5.7. No hosted database connection was made during this implementation; `.env` was not modified and no Git write operations were performed.
