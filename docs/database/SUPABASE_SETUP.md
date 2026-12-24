# Supabase Setup Guide — TradeX Shared Database

**Updated:** 2026-12-24
**Repository:** <https://github.com/jatinrahinj2006-boop/TradeX> — integration branch **`backend-integration`**. **Never push to `main`.**
**Existing Supabase project:** ref `wuoqplbcokhuxpexkajx` (do **not** create another project without approval).
**Direct host from the dashboard:** `db.wuoqplbcokhuxpexkajx.supabase.co:5432`, database `postgres`, admin user `postgres`.
**Shared pooler host (copied from Dashboard → Connect, 2026-12-24):** `aws-1-eu-west-1.pooler.supabase.com` — session mode port `5432`, transaction mode port `6543`.
**Confirmed project facts:** plan **Free**, region **eu-west-1**, server **PostgreSQL 17.12** (aarch64, UTF-8, UTC).

> **No secrets in this file or in Git.** Database passwords, connection strings that contain passwords, `service_role` keys and `anon` keys must never be written to tracked files, chat messages, screenshots or commits. `.env` is ignored (`.gitignore` covers `.env`, `.env.*` except `.env.example`, `backups/`, `*.dump`, `*.backup`, `*.pgpass`).

---

## 1. Current status (what we know and what is still unverified)

| Item | Status |
| --- | --- |
| Supabase account and organization | Already exist (user-confirmed). No new account or organization needed. |
| Project existence | **Exists**: ref `wuoqplbcokhuxpexkajx`; the dashboard shows its direct connection parameters. No additional project was created. |
| Plan | **Confirmed Free** by the user (2026-12-24). No paid add-ons enabled. |
| Region | **Confirmed `eu-west-1`** by the user (2026-12-24); shared pooler host `aws-1-eu-west-1.pooler.supabase.com`. The region is permanent; do not recreate the project. |
| Hosted TradeX schema / roles | **Provisioned 2026-12-24 after explicit user approval.** `01_roles.sql` created the six `tradex_*` roles; both migrations (`000`, `001`) were applied; `02_grants.sql` applied ownership, least-privilege grants and Data API hardening. All 7 TradeX tables + `schema_migrations` are owned by `tradex_owner`. Hosted `public` was empty before provisioning. The local `.env` runtime URL now uses `tradex_app` (user-confirmed 2026-12-24); passwords/login for `tradex_migrator`, `tradex_research`, `tradex_marketdata` and `tradex_ro` have not been re-verified. |
| `DATABASE_URL` in local `.env` | Configured with the **runtime** `tradex_app.<ref>` URL through the **transaction pooler** (port 6543, `sslmode=require`) — user-confirmed and checked locally on 2026-12-24 without printing values. The app no longer targets the provisioning admin URL. The `tradex_app` role has only its documented least-privilege grants (`research_runs` SELECT/column INSERT/column UPDATE; `research_context_snapshots` SELECT/INSERT), so runtime verification must not read `schema_migrations` or the other five tables. |
| `TRADEX_ADMIN_DATABASE_URL` | **Not configured** as of 2026-12-24. Required exclusively for administrative verification (`verify_connectivity.py --admin`, or the legacy aliases `--all`/`--grants`). It never falls back to `DATABASE_URL` or `DB_*`; when missing/blank, administrative mode exits 2 without connecting. |
| Data to migrate | Local `tradex_test` and `backend_db` both have **0 rows** in every table; hosted TradeX tables also have **0 rows**. No data transfer needed as of 2026-12-24; re-check counts immediately before any cutover. |
| Local database | Unchanged and still operational. Keep it running until hosted access is verified. |

### 1.1 Important: direct connection is IPv6-only on Free

`db.wuoqplbcokhuxpexkajx.supabase.co` resolves to an **IPv6 (`AAAA`) address only**. From this Windows workstation, TCP to that IPv6 address on port 5432 failed (no usable IPv6 route). Free-plan projects do not include the paid IPv4 add-on for direct connections.

**Consequence:** use the **shared pooler (Supavisor)**, which is IPv4-reachable on the Free plan.

| Use | Pooler mode | Port | Username format | Notes |
| --- | --- | --- | --- | --- |
| Admin / one-time setup (`01_roles.sql`, `02_grants.sql`, password setting) and `verify_connectivity.py --admin` | Session mode (or SQL Editor in the dashboard) | `5432` | `postgres.<project-ref>` or `tradex_migrator.<project-ref>` | Admin only. Do not use for the application `DATABASE_URL`. For administrative verification, put this URL only in `TRADEX_ADMIN_DATABASE_URL`. |
| Schema migrations (`scripts/db/migrate.py`) | Session mode | `5432` | `tradex_migrator.<project-ref>` | Recommended for DDL. Advisory transaction lock and `SET LOCAL ROLE` work here. |
| Backend application runtime (`DATABASE_URL` in `.env`) | Transaction mode | `6543` | `tradex_app.<project-ref>` (or `tradex_research.<project-ref>`) | Prepared statements disabled in code (`prepare_threshold=None`); one short-lived connection per operation. |
| Direct `db.<ref>.supabase.co:5432` | Direct | `5432` | `postgres` | IPv6-only on Free; not usable from this workstation. Fine only on an IPv6-capable network, e.g. some CI or mobile networks. |

For this project the Dashboard → **Connect** dialog showed `aws-1-eu-west-1.pooler.supabase.com` for both Session pooler (port `5432`) and Transaction pooler (port `6543`); both were reachable from this workstation. If the project or pooler ever changes, copy the exact host from Dashboard → **Connect** — do not guess it.

> Usernames for custom roles through the shared pooler always include the project ref: `<role>.<project-ref>` (for example `tradex_app.wuoqplbcokhuxpexkajx`).
>
> Administrative verification never assumes a username is privileged. It checks the database catalog (`pg_has_role(current_user, 'tradex_owner', 'MEMBER')`); if `tradex_owner` does not exist or the connected role is not a member, it fails closed with exit code `2` and a sanitized message. On the provisioned project both `postgres` and `tradex_migrator` are members of `tradex_owner`; `tradex_migrator` is the least-privilege choice once its password is set.

---

## 2. Step 1 — Confirm the existing project (read-only, dashboard only)

> **Completed 2026-12-24:** user confirmed Free plan and region `eu-west-1`; read-only catalog inspection found `public` empty (0 relations, 0 functions) before provisioning. Steps retained for reference / future verification.

1. Open the organization that already exists and select project `wuoqplbcokhuxpexkajx` (shown as `db.wuoqplbcokhuxpexkajx.supabase.co`). **Do not create a new project.**
2. Confirm the plan is **Free** (Organization → Billing). Decline paid add-ons (e.g. IPv4 add-on, Pro upgrade, compute add-on).
3. Note the region (Project Settings → General) and keep it; it cannot be changed in place.
4. Check whether the project is empty for TradeX purposes: open **Table Editor** / **SQL Editor** and run the read-only query below. If any `public` table already has data or a same-named TradeX table exists, stop and report before running anything else.

   ```sql
   SELECT c.relname AS table_name,
          (xpath('/row/c/text()',
                 query_to_xml(format('SELECT count(*) AS c FROM public.%I', c.relname),
                              false, true, '')))[1]::text::bigint AS row_count
     FROM pg_class c
     JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relkind = 'r'
    ORDER BY 1;
   ```

5. In **Connect**, copy both connection strings *without sending them through chat* into your password manager:
   - **Session pooler** string (host, port `5432`, user `postgres.<ref>` initially).
   - **Transaction pooler** string (host, port `6543`, user `postgres.<ref>` initially).
   - Keep the project's database password (set when the project was created) in the team password manager only.

---

## 3. Step 2 — Configure credentials securely (never in chat, Git or frontend code)

Each developer keeps their own ignored `.env` in the repository root (`C:\Users\fular\backend-project\.env`). Process environment variables override `.env` values.

1. Edit the ignored `.env` locally (or set process env vars). Replace placeholders with real values from the password manager.
2. **Percent-encode** any reserved characters in the password: `@` → `%40`, `:` → `%3A`, `/` → `%2F`, `?` → `%3F`, `#` → `%23`, `[` → `%5B`, `]` → `%5D`, `%` → `%25`, `&` → `%26`.
3. TLS is required: `app/core/config.py` adds `sslmode=require` automatically for any non-local host; keep `?sslmode=require` in URLs for clarity.
4. `DATABASE_URL` takes precedence over `DB_*`. Leaving `DATABASE_URL` empty keeps the existing local setup working unchanged.

**Backend runtime example (transaction pooler — currently configured in the local ignored `.env`):**

```dotenv
DATABASE_URL=postgresql://tradex_app.wuoqplbcokhuxpexkajx:<TRADEX_APP_PASSWORD>@aws-1-eu-west-1.pooler.supabase.com:6543/postgres?sslmode=require
```

**Administrative verification only (separate setting; never used by the app):**

```dotenv
# Set only when running scripts/db/verify_connectivity.py --admin.
# Never put an admin or owner-member URL in DATABASE_URL.
TRADEX_ADMIN_DATABASE_URL=postgresql://tradex_migrator.wuoqplbcokhuxpexkajx:<TRADEX_MIGRATOR_PASSWORD>@aws-1-eu-west-1.pooler.supabase.com:5432/postgres?sslmode=require
```

`TRADEX_ADMIN_DATABASE_URL` is read only by `get_admin_database_config()` / administrative verification. It never falls back to `DATABASE_URL`, `DB_*` or any default. When it is missing or blank, `verify_connectivity.py --admin` (and aliases `--all` / `--grants`) exits `2` without opening a connection. `postgres.<ref>` also passes the catalog membership guard, but `tradex_migrator.<ref>` is the least-privilege admin option once its password is set.

**Historical provisioning example (not the current runtime `.env`; use only for one-time setup/migrations):**

```dotenv
# Example shape only - host confirmed from Dashboard -> Connect.
# Replace <DB_PASSWORD> with the percent-encoded project DB password.
# Do not leave this admin URL in DATABASE_URL.
DATABASE_URL=postgresql://postgres.wuoqplbcokhuxpexkajx:<DB_PASSWORD>@aws-1-eu-west-1.pooler.supabase.com:5432/postgres?sslmode=require
```

**Local development fallback (unchanged, default in `.env.example`):**

```dotenv
DATABASE_URL=
DB_HOST=localhost
DB_PORT=5432
DB_NAME=backend_db
DB_USER=postgres
DB_PASSWORD=<local-password>
```

Do **not** paste passwords into this chat, source files, commits, screenshots, issues, or frontend/browser JavaScript. Do not store credentials in `.vscode/` or any tracked file. Long-lived `service_role`/`anon` API keys are not needed for TradeX (it uses direct PostgreSQL connections only).

---

## 4. Step 3 — One-time hosted provisioning (completed 2026-12-24 after explicit approval)

> **Status: completed 2026-12-24** on project `wuoqplbcokhuxpexkajx` (user confirmed Free plan, region `eu-west-1`, and approved the hosted changes). The SQL files create only the documented TradeX objects and roles; they do not drop, reset, or modify unrelated objects. Commands below are retained as the record and for any future project; do not run provisioning on another project without explicit approval. **The interactive role-password step (§4.2) is partially complete:** `tradex_app` is configured in the local `.env`; passwords/login for `tradex_migrator`, `tradex_research`, `tradex_marketdata` and `tradex_ro` have not been re-verified here.

### 4.1 Create roles (no passwords in SQL files)

As admin (`postgres.<ref>` through the session pooler, or paste the file into Dashboard → SQL Editor). Use `psql -W` so the password is prompted interactively instead of being placed on the command line:

```powershell
& "C:\Program Files\PostgreSQL\19\bin\psql.exe" -h aws-1-eu-west-1.pooler.supabase.com -p 5432 -U postgres.wuoqplbcokhuxpexkajx -d postgres -W -X -v ON_ERROR_STOP=1 -f scripts\db\01_roles.sql
```

**Executed 2026-12-24:** exit 0; six `tradex_*` roles created.

What `scripts/db/01_roles.sql` does (idempotent):

| Role | Login | Purpose |
| --- | --- | --- |
| `tradex_owner` | NOLOGIN | Owns all TradeX objects; no password possible |
| `tradex_migrator` | LOGIN | Migration administrator; inherits `tradex_owner` |
| `tradex_app` | LOGIN | Backend application runtime |
| `tradex_research` | LOGIN | Member 2 research service runtime |
| `tradex_marketdata` | LOGIN | Member 3 market-data service runtime (USAGE only; **no table grants yet**) |
| `tradex_ro` | LOGIN | Read-only inspection (`default_transaction_read_only = on`) |

SQL Editor alternative: paste the contents of `scripts/db/01_roles.sql` and run. Do not paste passwords into the SQL Editor.

### 4.2 Set role passwords interactively (**partially complete — remaining roles pending**)

> **Status as of 2026-12-24:** `tradex_app` is configured in the local ignored `.env` (user-confirmed) and its runtime connections reach the restricted-grant errors described earlier. The other four login roles (`tradex_migrator`, `tradex_research`, `tradex_marketdata`, `tradex_ro`) were created without passwords and their current password/login state has not been re-verified here. Passwords must never be shared in chat or written to files.

Connect as admin with `psql` through the session pooler and use `\password` (it prompts without echoing and does not put the password in SQL history):

```powershell
& "C:\Program Files\PostgreSQL\19\bin\psql.exe" -h aws-1-eu-west-1.pooler.supabase.com -p 5432 -U postgres.wuoqplbcokhuxpexkajx -d postgres -W -X
```

```text
\password tradex_migrator
\password tradex_research
\password tradex_marketdata
\password tradex_ro
\quit
```

(Use `\password tradex_app` only when rotating or setting that role's password; it is already configured in the local `.env`.)

Generate each password with a password manager (long random). Store them in the shared team password manager and distribute according to `TEAM_ACCESS_AND_SECURITY.md`. Database passwords must meet Supabase's policy (letters, digits, symbols; avoid characters that need percent-encoding where practical, or encode them in URLs).

> Avoid setting role passwords via ad-hoc `ALTER ROLE ... PASSWORD '...'` statements typed into the SQL Editor, because SQL Editor queries can be retained in project query history/logs.

### 4.3 Apply migrations (session pooler, `tradex_migrator`)

Set `DATABASE_URL` in the environment **for that shell only** (so it is not saved anywhere), using the session pooler host, port `5432`, user `tradex_migrator.<ref>`:

```powershell
# The password is prompted securely and held only in this process environment.
$sec = Read-Host "tradex_migrator password" -AsSecureString
$pw = [System.Net.NetworkCredential]::new("", $sec).Password
$env:DATABASE_URL = "postgresql://tradex_migrator.wuoqplbcokhuxpexkajx:$([uri]::EscapeDataString($pw))@aws-1-eu-west-1.pooler.supabase.com:5432/postgres?sslmode=require"
Remove-Variable pw, sec

# From the repository root, with the project virtual environment:
.\.venv\Scripts\python.exe scripts\db\migrate.py status
.\.venv\Scripts\python.exe scripts\db\migrate.py apply --dry-run
.\.venv\Scripts\python.exe scripts\db\migrate.py apply
Remove-Item Env:DATABASE_URL
```

- `apply` runs each file in its own transaction in filename order, takes a transaction-level advisory lock, and records version + SHA-256 + execution time in `public.schema_migrations`.
- When `tradex_owner` exists and the login is a member, `SET LOCAL ROLE tradex_owner` makes `tradex_owner` the owner of every created table.
- Existing objects with the same names fail loudly (no `IF NOT EXISTS`, no destructive commands); nothing is dropped or overwritten.
- Re-running `apply` skips already-applied files and detects edited files by checksum mismatch.
- Never use `mark` unless you have verified the schema already matches the file (e.g. adopting the existing local schema, not the empty Supabase project).

**Executed 2026-12-24:** because role passwords were not yet set, the migrations were applied using the admin session-pooler login (`postgres.wuoqplbcokhuxpexkajx`) already configured in `.env`; the runner executed `SET LOCAL ROLE tradex_owner`, so every created object is owned by `tradex_owner` and `schema_migrations.applied_by` is `tradex_owner`. Results: `status` showed tracking absent with both pending; `apply --dry-run` executed nothing; `apply` applied `000_baseline_core_schema.sql` (843 ms) and `001_research_context_snapshots.sql` (820 ms); final `status` showed both applied. Future migrations should use `tradex_migrator.<ref>` as shown above once its password is set.

Expected result: `000_baseline_core_schema.sql` and `001_research_context_snapshots.sql` applied; 7 TradeX tables + `schema_migrations`.

### 4.4 Apply ownership, least-privilege grants and Data API hardening

Still as admin (`postgres.<ref>` through the session pooler, or paste into SQL Editor):

```powershell
& "C:\Program Files\PostgreSQL\19\bin\psql.exe" -h aws-1-eu-west-1.pooler.supabase.com -p 5432 -U postgres.wuoqplbcokhuxpexkajx -d postgres -W -X -v ON_ERROR_STOP=1 -f scripts\db\02_grants.sql
```

**Executed 2026-12-24:** exit 0.

`scripts/db/02_grants.sql` (idempotent, one transaction):

- transfers TradeX tables and `schema_migrations` to `tradex_owner`;
- revokes everything from `PUBLIC`, runtime roles and (when they exist) Supabase API roles `anon`, `authenticated`, `service_role`;
- grants `tradex_app` and `tradex_research` exactly: `research_runs` SELECT, INSERT(objective, universe, timeframe, status), UPDATE(status, context_version); `research_context_snapshots` SELECT, INSERT. **No DELETE, TRUNCATE, DDL or ownership.**
- grants `tradex_ro` SELECT on TradeX tables, `schema_migrations`, and future tables created by `tradex_owner`;
- `tradex_marketdata` gets schema USAGE only until Member 3's tables arrive through a reviewed migration;
- revokes API-role (`anon`, `authenticated`, `service_role`) default privileges for objects created by `tradex_owner` **and** by `postgres` in `public` (the `storage` schema defaults are Supabase-internal and untouched).

### 4.5 Verify the hosted database (read-only) — runtime vs administrative

`scripts/db/verify_connectivity.py` has two separate modes. Both use a `READ ONLY` transaction, `prepare_threshold=None`, never modify data/schema/roles, never inspect grants through the runtime connection, and never print connection strings, hosts, passwords or other credentials.

**Runtime verification (default) — intended for `tradex_app`:**

```powershell
.\.venv\Scripts\python.exe scripts\db\verify_connectivity.py
```

- Uses `DATABASE_URL` (or the local `DB_*` fallback) exactly like the application; for hosted runtime that is `tradex_app.<ref>` through the transaction pooler (port 6543).
- Checks connectivity/server identity and **only** the two core tables `research_runs` and `research_context_snapshots` (presence/accessibility and row counts via read-only `SELECT count(*)`).
- **Never** reads `schema_migrations`, never counts or reads the five baseline-only tables (`agent_findings`, `strategy_versions`, `experiments`, `deployments`, `trade_outcomes`), and never runs role/privilege checks. It therefore works with the restricted `tradex_app` grants without weakening them.
- Exit codes: `0` = connectivity and both core tables readable; `1` = missing table, permission failure or database error; `2` = runtime configuration error.

**Administrative verification — requires an explicit admin connection:**

```powershell
.\.venv\Scripts\python.exe scripts\db\verify_connectivity.py --admin
```

- Uses **`TRADEX_ADMIN_DATABASE_URL` exclusively** (for example `tradex_migrator.<ref>` or `postgres.<ref>` through the session pooler, port 5432). It never falls back to `DATABASE_URL`, `DB_*` or any default; if the setting is missing, blank or invalid, it exits `2` without connecting.
- First verifies from the catalog that the connected role is a member of `tradex_owner` (`pg_has_role(current_user, 'tradex_owner', 'MEMBER')`); if the role does not exist or membership is false, it fails closed with exit `2` and a sanitized error.
- Checks all seven schema tables (presence and row counts), `schema_migrations` presence and applied versions, and runtime role grants on `research_runs` (`tradex_app`, `tradex_research`, `tradex_marketdata`, `tradex_ro`).
- `--all` and `--grants` remain accepted as backward-compatible **administrative aliases** for `--admin`; both require `TRADEX_ADMIN_DATABASE_URL` and run the full administrative suite. Do not pass them with the runtime `.env` expecting runtime checks.
- Exit codes: `0` = all admin checks passed; `1` = missing objects or database error; `2` = configuration error or administrative access refused.

**Historical hosted evidence (2026-12-24, exit 0):** the pre-split script was run once with the admin session-pooler URL (connected as `postgres`, a catalog member of `tradex_owner`) using the legacy `--all --grants` flags. Under the current CLI the equivalent command is `verify_connectivity.py --admin` with `TRADEX_ADMIN_DATABASE_URL` set. The output was:

Actual hosted result (exit 0):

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

Additional read-only audit findings (2026-12-24):

- All 8 relations (7 TradeX tables + `schema_migrations`) are owned by `tradex_owner`; all 7 tables have 0 rows; `schema_migrations` has 2 rows with `applied_by = tradex_owner`.
- `tradex_app` and `tradex_research`: `research_runs` SELECT on all columns, INSERT on `objective`, `universe`, `timeframe`, `status`, UPDATE on `status`, `context_version` (column-level only); `research_context_snapshots` SELECT + INSERT; **no** DELETE, TRUNCATE, REFERENCES, TRIGGER, MAINTAIN or DDL; cannot read `schema_migrations`; no access to the other 5 tables.
- `tradex_marketdata`: no table privileges (schema USAGE only).
- `tradex_ro`: SELECT on the 7 TradeX tables + `schema_migrations`; `default_transaction_read_only = on`.
- `anon`, `authenticated`, `service_role`: **zero** table/column privileges; `information_schema.role_table_grants` returns no rows for them in `public`; none appear in any TradeX relation ACL; `PUBLIC` appears in none. They still have schema USAGE on `public` (Supabase default, no object access).
- Role attributes: none of the `tradex_*` roles is superuser/createrole/createdb/bypassrls; `tradex_owner` is NOLOGIN NOINHERIT; `tradex_owner` members are `postgres` (admin) and `tradex_migrator` (inherit/set).
- Default privileges: `tradex_owner` in `public` grants future tables SELECT to `tradex_ro`; `postgres` in `public` no longer grants API roles any table/sequence/function privileges (only `postgres` itself). Supabase `storage` schema defaults are untouched.
- Catalog parity with local schemas: 6 baseline tables — columns 48/48, PK/FK/CHECK/UNIQUE constraints 20/20, indexes 6/6 identical to `backend_db`; `research_runs` + `research_context_snapshots` — columns 13/13, constraints 9/9, indexes 2/2 identical to `tradex_test`.
- Not yet verified here: the default runtime `verify_connectivity.py` run against hosted with the configured `tradex_app` `.env`, `/db-check` and app-flow tests against hosted runtime, and hosted administrative verification with an explicit `TRADEX_ADMIN_DATABASE_URL` (not configured yet; no hosted connection was made while implementing the verifier split). Login/TLS for `tradex_migrator`, `tradex_research`, `tradex_marketdata` and `tradex_ro` is also not re-verified; `tradex_app` is configured in the local `.env` and user-confirmed.

Admin check for API-role table grants (run in SQL Editor; **returned zero rows** on 2026-12-24):

```sql
SELECT grantee, table_name, string_agg(privilege_type, ',' ORDER BY privilege_type) AS privileges
  FROM information_schema.role_table_grants
 WHERE table_schema = 'public'
   AND grantee IN ('anon', 'authenticated', 'service_role')
 GROUP BY 1, 2
 ORDER BY 1, 2;
```

### 4.6 Switch the backend runtime to the hosted database — **`.env` updated; end-to-end runtime verification pending**

> **Status 2026-12-24:** the ignored local `.env` `DATABASE_URL` now uses `tradex_app.<ref>` through the **transaction pooler** (port `6543`, pooler host, `sslmode=require`) per user confirmation and a non-secret local check. The admin provisioning URL is no longer the runtime target. Hosted runtime `/db-check`, `db_test.py` and default-mode hosted verification have not yet been run by the assistant (the verifier-split task explicitly prohibited hosted connections).

Remaining verification steps (only when hosted access is approved):

1. Done: put the **transaction pooler** URL for `tradex_app.<ref>` (port `6543`) into the ignored local `.env` as `DATABASE_URL`; keep local `DB_*` as fallback.
2. Run `python scripts/db/verify_connectivity.py` (default runtime mode: connectivity + `research_runs` and `research_context_snapshots` only) with the runtime `.env`.
3. Confirm `python db_test.py` succeeds (prints only the database name), then check the application's health endpoint `GET /db-check` against hosted runtime.
4. Optional admin check: configure `TRADEX_ADMIN_DATABASE_URL` separately (session pooler `tradex_migrator.<ref>` or `postgres.<ref>`) and run `verify_connectivity.py --admin`. Never put that admin URL in `DATABASE_URL`.
5. Keep the local database and its backups untouched until hosted verification is signed off.

---

## 5. Supabase Free plan facts and operating requirements

Checked against Supabase documentation in December 2026:

| Topic | Free plan behavior | TradeX impact / action |
| --- | --- | --- |
| Price | $0, no paid add-ons | Do not enable Pro, IPv4 add-on, compute or storage add-ons. |
| Projects | 2 active projects per organization | Use the existing project `wuoqplbcokhuxpexkajx`; do not create more. |
| Database size | 500 MB per project | Current data is 0 rows; both local DBs together are ~17 MB including system catalogs. Monitor `research_context_snapshots` growth (insert-only). |
| Compute | Shared CPU / 500 MB RAM | Fine for development / small team. |
| Egress | 5 GB/month | Fine for development API traffic. |
| Automatic backups | **None** | Run `scripts/db/backup.ps1` (or hosted equivalent) on a schedule and keep dumps off-repo / encrypted. See `BACKUP_AND_RESTORE.md`. |
| Pausing | Projects with low activity for **7 days** are paused; can be resumed from Dashboard within up to 1 year | Resume from dashboard when needed; regular development activity avoids pauses. Paused DB is unreachable until resumed. |
| Logs | 1 day retention | Do not rely on logs for long-term audit. |
| Region | Permanent after creation | Confirmed `eu-west-1`; do not recreate. |
| PostgreSQL version | New projects default to 17; 15 and 17 supported | TradeX schema needs no extension; SQL migrations are portable across 15/17/19. |
| Auth / Storage / Realtime / Edge Functions | Available but not needed | TradeX must not depend on them. No Supabase Auth users, buckets, or client API keys required. |
| Data API (PostgREST) | Can expose `public` tables if `anon`/`authenticated`/`service_role` have grants | Verified revoked on hosted TradeX tables; `02_grants.sql` also revoked API-role defaults for `tradex_owner` and `postgres` in `public` (hosted `postgres` defaults for `public` now grant only to `postgres`; `storage` schema defaults untouched). Optionally disable the Data API in dashboard settings if unused. |
| RLS | Disabled on TradeX tables | Acceptable because only dedicated PostgreSQL roles connect and API roles are revoked. Security Advisor may still warn about RLS in `public`; document as accepted risk. If RLS is later enabled, policies for `tradex_app`, `tradex_research`, `tradex_ro`, `tradex_migrator`/`tradex_owner` are required or access breaks. |
| Pooler transaction mode (6543) | Does not support prepared statements or session-level state | Code sets `prepare_threshold=None`; migrations use session mode 5432. |
| Pooler session mode (5432) | Supports session state | Use for migrations, admin `psql` and `verify_connectivity.py --admin` via `TRADEX_ADMIN_DATABASE_URL`; not required for app. |

---

## 6. Troubleshooting

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| `Network is unreachable` / connection timeout to `db.<ref>.supabase.co` | Direct host is IPv6-only; network has no IPv6 route | Use the shared pooler host from Dashboard → Connect instead. |
| `password authentication failed for user "tradex_app"` | Username missing `.<project-ref>` suffix on the pooler, wrong password, or password not set for that role (`tradex_app` is configured in local `.env`; other `tradex_*` login passwords depend on admin setup) | Use `tradex_app.<project-ref>`; verify the password in the password manager; percent-encode reserved characters in URLs; run §4.2 `\password` as admin if a role password is missing. |
| `Configuration error: TRADEX_ADMIN_DATABASE_URL must be set explicitly...` | Administrative flag used without explicit admin configuration | Set `TRADEX_ADMIN_DATABASE_URL` (session pooler admin URL) only for admin verification. Default runtime verification does not need it and uses `DATABASE_URL`/`DB_*`. It never falls back. |
| `Administrative verification refused: the connected role is not a member of tradex_owner` (or `tradex_owner does not exist`) | `TRADEX_ADMIN_DATABASE_URL` points at a runtime role, wrong project, or `tradex_owner`/membership is missing | Use `tradex_migrator.<project-ref>` (or `postgres.<project-ref>`) through the session pooler; verify `01_roles.sql` membership from the database catalog. Do not reuse the runtime `DATABASE_URL`. Exit code is `2`; no data is changed. |
| `permission denied for table schema_migrations` during default verification | Runtime role `tradex_app` cannot read `schema_migrations` by design; an outdated verifier or wrong mode was used | Use the current default mode (`verify_connectivity.py`), which never touches `schema_migrations`; run administrative verification only with `--admin` and `TRADEX_ADMIN_DATABASE_URL`. Do not broaden runtime grants. |
| `prepared statement ... does not exist` / protocol errors on port 6543 | Prepared statements under transaction pooling | App already uses `prepare_threshold=None`; do not enable auto-prepare in scripts; use session mode 5432 for admin tooling such as `pg_dump`/`pg_restore`. |
| `permission denied for schema public` during migration | `01_roles.sql` not run or `tradex_migrator` lacks `tradex_owner` membership | Run `01_roles.sql` as admin; verify `GRANT tradex_owner TO tradex_migrator`. |
| `migrate.py apply` fails with `relation already exists` | Hosted project is not empty or migration was partially applied outside the runner | Stop; inspect `public` tables; do not drop anything; report for review. |
| `DATABASE_URL must be ...` | Malformed URL or unencoded reserved character | URL-encode the password; use `postgresql://user:pass@host:port/dbname?sslmode=require`; the error never echoes values. |
| `Configuration error` on empty `.env` | `DATABASE_URL` empty and `DB_*` missing | Keep existing local `DB_*` values as fallback or set `DATABASE_URL`. |
| Project paused | 7 days without activity on Free | Resume from Dashboard; retry connectivity. |
| `pg_restore` errors about `transaction_timeout` | Local PG19 dump restored into PG15 | Do not restore the PG19 archive to create Supabase schema; use migrations (see `BACKUP_AND_RESTORE.md` §4.3). |

---

## 7. Quick command reference

```powershell
# From C:\Users\fular\backend-project with .venv activated or explicit python path
.\.venv\Scripts\python.exe scripts\db\migrate.py status
.\.venv\Scripts\python.exe scripts\db\migrate.py apply --dry-run
.\.venv\Scripts\python.exe scripts\db\migrate.py apply
# Runtime verification (uses DATABASE_URL -> tradex_app transaction pooler, or local DB_*)
.\.venv\Scripts\python.exe scripts\db\verify_connectivity.py
# Administrative verification (requires TRADEX_ADMIN_DATABASE_URL; never falls back)
.\.venv\Scripts\python.exe scripts\db\verify_connectivity.py --admin
# Legacy aliases for --admin (also require TRADEX_ADMIN_DATABASE_URL):
#   verify_connectivity.py --all --grants
.\.venv\Scripts\python.exe -m unittest discover -s tests
& "C:\Program Files\PostgreSQL\19\bin\psql.exe" -h aws-1-eu-west-1.pooler.supabase.com -p 5432 -U postgres.wuoqplbcokhuxpexkajx -d postgres -W -X -v ON_ERROR_STOP=1 -f scripts\db\01_roles.sql
& "C:\Program Files\PostgreSQL\19\bin\psql.exe" -h aws-1-eu-west-1.pooler.supabase.com -p 5432 -U postgres.wuoqplbcokhuxpexkajx -d postgres -W -X -v ON_ERROR_STOP=1 -f scripts\db\02_grants.sql
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\db\backup.ps1 -Database tradex_test
```

**Git/branch reminder:** work destined for the team repository goes to **`backend-integration`** only. **Never push to `main`.** No push, merge, rebase, branch switch or reset has been performed by the assistant.
