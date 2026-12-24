# TradeX Backup and Restore Procedure

**Updated:** 2026-12-24
**Scope:** local PostgreSQL 19.0 (`localhost:5432`), databases `tradex_test` (required) and `backend_db` (the database the current `.env` points to).

> **Never commit dumps or credentials.** Backups live **outside** the Git repository. `.gitignore` also excludes `backups/`, `*.dump`, `*.backup`, `*.sql.gz`, `*.dump.gz`, `*.pgpass`, `.env` and `.env.*` (except `.env.example`). No dump has been or should be uploaded to GitHub or sent through chat.

---

## 1. What was backed up (2026-12-24)

| Database | Backup file (outside repo) | Size | SHA-256 |
| --- | --- | --- | --- |
| `tradex_test` | `C:\Users\fular\TradeX\backups\database\tradex_test_20261224_094300.dump` | 8,401 bytes | `11eb71265b347e8950ecf981c68ecb28cc3ab00f3813f821056d268aadd97aea` |
| `backend_db` | `C:\Users\fular\TradeX\backups\database\backend_db_20261224_094303.dump` | 12,980 bytes | `a6407770c4b907e5dd3c177fd337d90c01df58ee8df202a6afab3c3473c89dbe` |

Each `.dump` has a sibling `.sha256` checksum file. Format: **pg_dump custom format** (`--format=custom --compress=6`), created by `pg_dump.exe` 19.0 against PostgreSQL 19.0. Archive version 1.16, gzip compression.

**Contents of `tradex_test` backup (25 TOC entries):** schema `public` ACL; tables `research_runs`, `research_context_snapshots`; table data (0 rows each); all column defaults; primary keys; check constraints; foreign key; indexes; table and column ACLs (including `tradex_test_runner` grants); owner `postgres`. No extensions/functions/sequences/triggers existed to include.

**Contents of `backend_db` backup:** the six tables (`research_runs`, `agent_findings`, `strategy_versions`, `experiments`, `deployments`, `trade_outcomes`), PKs, FKs, checks, defaults, data (0 rows each), owner `postgres`.

Earlier backups are never overwritten: every run writes a new timestamped file and aborts if the target name or checksum file already exists.

---

## 2. Reproducible backup procedure

### 2.1 Scripted (recommended)

From the repository root:

```powershell
# tradex_test (default)
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\db\backup.ps1 -Database tradex_test

# backend_db as well
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\db\backup.ps1 -Database backend_db

# Optional explicit location outside Git and explicit server/version
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\db\backup.ps1 `
  -Database tradex_test -BackupDir D:\TradeXBackups -PGHost localhost -Port 5432 -UserName postgres
```

Behaviour of `scripts/db/backup.ps1`:

- Uses `pg_dump.exe` from `C:\Program Files\PostgreSQL\19\bin` (override with `-PgBin`).
- Refuses to write if the resolved backup directory is inside the repository.
- Password source: `PGPASSWORD` in the process environment if set; otherwise `DB_PASSWORD` from the ignored local `.env` **only when** `DB_HOST`, `DB_PORT` and `DB_USER` match the parameters. The password is passed to the child process via `PGPASSWORD` only, never on the command line, never printed, and the environment is restored afterwards.
- Command executed (equivalent):

  ```text
  pg_dump --format=custom --compress=6 --no-password \
          --file=<BackupDir>\<database>_<yyyyMMdd_HHmmss>.dump \
          --dbname=<database> --host=<host> --port=<port> --username=<user>
  ```

- On `pg_dump` failure: removes the partial dump and exits with an error.
- On success: writes `<file>.sha256` (`<sha256>  <filename>`) with `Get-FileHash -Algorithm SHA256`.

Default output directory: `%USERPROFILE%\TradeX\backups\database` (i.e. `C:\Users\fular\TradeX\backups\database`).

### 2.2 Manual equivalent (pgAdmin / psql host)

```powershell
# Set PGPASSWORD in the current process only (never echo it, never put it in a file inside the repo)
$env:PGPASSWORD = Read-Host -AsSecureString | ConvertFrom-SecureString -AsPlainText
& "C:\Program Files\PostgreSQL\19\bin\pg_dump.exe" `
  --format=custom --compress=6 --no-password `
  --file="$env:USERPROFILE\TradeX\backups\database\tradex_test_$(Get-Date -Format yyyyMMdd_HHmmss).dump" `
  --dbname=tradex_test --host=localhost --port=5432 --username=postgres
Remove-Item Env:PGPASSWORD
Get-FileHash -Algorithm SHA256 <the-dump-file>
```

Keep backups in at least two places (e.g. local disk + encrypted cloud drive/password-manager attachment). On Supabase Free there are **no automatic backups**, so schedule this script (e.g. daily) and keep copies outside the Free project as well.

---

## 3. Inspecting a backup (non-destructive)

```powershell
$pg = "C:\Program Files\PostgreSQL\19\bin"
$dump = "$env:USERPROFILE\TradeX\backups\database\tradex_test_20261224_094300.dump"

# 1. Checksum
(Get-FileHash -Algorithm SHA256 $dump).Hash.ToLower()
Get-Content "$dump.sha256"          # compare the first token

# 2. Table of contents (no database contact)
& "$pg\pg_restore.exe" --list $dump

# 3. Render restore SQL to stdout for review (no database contact)
& "$pg\pg_restore.exe" --file=- --no-owner --no-privileges $dump | Select-Object -First 80
```

### Verified on 2026-12-24

- SHA-256 of `tradex_test_20261224_094300.dump` matched its `.sha256` file.
- `pg_restore --list` showed 25 TOC entries, dump version 1.16, `Dumped from database version: 19.0`.
- Render-to-SQL succeeded; restore stream includes `SET transaction_timeout = 0;` (see §5).

---

## 4. Restore procedure

> **Destructive only to the target database you name.** Never restore over `tradex_test`, `backend_db`, or any database containing data you have not just backed up. Always restore into a **new empty database** and verify before switching anything. No restore was run against the original databases.

### 4.1 Local restore drill (verified 2026-12-24)

```powershell
$pg = "C:\Program Files\PostgreSQL\19\bin"
$dump = "$env:USERPROFILE\TradeX\backups\database\tradex_test_20261224_094300.dump"
$scratch = "tradex_restore_verify_" + (Get-Date -Format yyyyMMdd_HHmmss)   # MUST be a new name

# password for the admin role, process-only
$env:PGPASSWORD = Read-Host -AsSecureString | ConvertFrom-SecureString -AsPlainText

& "$pg\createdb.exe" -h localhost -p 5432 -U postgres -T template0 $scratch
& "$pg\pg_restore.exe" --exit-on-error --single-transaction -h localhost -p 5432 -U postgres -d $scratch $dump
if ($LASTEXITCODE -ne 0) { throw "restore failed; inspect $scratch, do not drop existing databases" }

# Verify (read-only)
& "$pg\psql.exe" -h localhost -p 5432 -U postgres -d $scratch -X -c "\dt public.*"
& "$pg\psql.exe" -h localhost -p 5432 -U postgres -d $scratch -X -c "SELECT count(*) FROM public.research_runs;"
& "$pg\psql.exe" -h localhost -p 5432 -U postgres -d $scratch -X -c "SELECT count(*) FROM public.research_context_snapshots;"

# Cleanup ONLY the throwaway database you just created (guarded by name prefix)
if ($scratch -like "tradex_restore_verify_*") { & "$pg\dropdb.exe" -h localhost -p 5432 -U postgres --force $scratch }
Remove-Item Env:PGPASSWORD
```

**Actually executed result:**

| Backup | Restore target (temporary) | Result | Verified after restore | Cleanup |
| --- | --- | --- | --- | --- |
| `tradex_test_20261224_094300.dump` | `tradex_restore_verify_tradex_test_20261224_094320` | `pg_restore --exit-on-error --single-transaction` exit 0, owners + ACLs included | 2 tables, 22 constraints, 0 rows each, `tradex_test_runner` SELECT grants present | scratch DB dropped, exit 0 |
| `backend_db_20261224_094303.dump` | `tradex_restore_verify_backend_db_20261224_094320` | exit 0, owners + ACLs included | 6 tables, 61 constraints, 0 rows each | scratch DB dropped, exit 0 |

After verification the server again contained only `backend_db`, `tradex_test`, `postgres` (plus templates), and both original databases were re-read with unchanged row counts (all 0).

### 4.2 Restoring to a different local database name (e.g. `tradex_restored`)

Same as 4.1: create a new database with `TEMPLATE template0`, run `pg_restore --exit-on-error --single-transaction -d tradex_restored <dump>`, verify, then point `DATABASE_URL` at it temporarily if needed. Do not overwrite an existing database.

### 4.3 Restoring/extracting into Supabase PostgreSQL 17 (migration path)

**Do not restore the PG19 custom archive directly to create the Supabase schema.** Reasons:

1. Supabase is PostgreSQL 17 (default for new projects) or 15; the dump was produced by PostgreSQL 19 tooling (archive version 1.16). Older `pg_restore` clients may refuse a newer archive, and the PG19 dump contains `SET transaction_timeout = 0;` (accepted by PG17, **not** by PG15).
2. Supabase's `postgres`/owner/role model differs; restoring ownership/ACLs from local would fail or create wrong privileges.
3. The schema is already reproducible from version-controlled migrations.

**Recommended path for hosted cutover (after approval):**

1. **Schema:** create the project, run `scripts/db/01_roles.sql`, apply migrations with `scripts/db/migrate.py apply` (owner role), then run `scripts/db/02_grants.sql`. This yields the same 7 tables/constraints/indexes as live (verified by catalog diff on PostgreSQL 19; SQL is PG15/17-compatible).
2. **Data (only if the pre-cutover audit finds rows):** export row data in a PG17-compatible form, for example CSV `COPY` per table in FK order, or a `pg_dump --data-only` reviewed and stripped of unsupported `SET` lines. Load into the empty Supabase tables inside a transaction, then compare exact row counts and checksums. Rows currently = **0**, so there is nothing to transfer today.
3. Verify schema, data, privileges and connectivity as described in `SUPABASE_SETUP.md` and `MIGRATION_REPORT.md`.
4. Keep the local databases untouched and operational until hosted verification is signed off.

**Fallback full restore into PG17 (if ever needed):** restore with `pg_restore` 19 against the target (it can talk to PG17), using `--no-owner --no-privileges` and `--data-only` for data into migration-created tables. For a PG15 target, remove `SET transaction_timeout = 0;` from a plain-SQL stream (`pg_restore -f -` piped through a filter, reviewed before execution). Not executed; requires approval.

---

## 5. Cross-version notes and limitations

- `pg_dump` / `pg_restore` **19.0** were used; they are installed with the local PostgreSQL 19 server.
- PG19 dumps contain `SET transaction_timeout = 0;`. Valid on PostgreSQL 17+, rejected on 15 and earlier unless filtered.
- Archive format `1.16` is produced by PG19's `pg_dump`. Always use a `pg_restore` at least as new as the archive (use the 19 binaries here).
- Local locale is `English_United States.1252`; Supabase is UTF-8. Data is UTF-8 (`server_encoding = UTF8`), so no encoding conversion is expected.
- Backups capture schema **and** data; ownership/ACLs are included in the archive. Use `--no-owner --no-privileges` only when restoring to an environment with a different role model.

## 6. Retention and cadence (recommended)

| When | Action |
| --- | --- |
| Before any schema or data change | `backup.ps1` for the target database, verify checksum |
| Daily during active development | Back up `tradex_test` (and any DB holding real research rows) |
| Before and after Supabase migration | Fresh backup of both local DBs; verify restore drill |
| Weekly | Copy newest dump + `.sha256` off-machine (encrypted) |
| Before deleting old dumps | Confirm at least the latest verified copy (and one previous generation) stays off-repo |
