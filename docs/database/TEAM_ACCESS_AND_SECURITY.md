# TradeX Team Database Access and Security

**Updated:** 2026-12-24
**Applies to:** hosted Supabase PostgreSQL (project `wuoqplbcokhuxpexkajx`) and the matching local role model.
**Related files:** `scripts/db/01_roles.sql`, `scripts/db/02_grants.sql`, `docs/database/SUPABASE_SETUP.md`.

This document describes who uses which database role, how credentials are stored and rotated, and the security rules for the three team members. It contains **no passwords, keys or connection strings with credentials**.

---

## 1. Principles

1. **No one connects as `postgres` from the application.** `postgres` is the project administrator used only for one-time provisioning and role password changes, through the dashboard SQL Editor or an admin `psql` session.
2. **Runtime roles are least-privilege.** They can execute only the operations the current code performs. No runtime role can `DELETE`, `TRUNCATE`, alter schema, create tables, or read migration history. (`tradex_ro` is the read-only inspection role, not an application runtime role; it may read `schema_migrations` as well as the TradeX tables.)
3. **Ownership is separate from login.** `tradex_owner` (NOLOGIN) owns every TradeX object; no human or service logs in as the owner.
4. **No Supabase client keys for TradeX.** The backend uses direct PostgreSQL connections. Do not use or distribute `service_role` or `anon` API keys, do not enable Supabase Auth/Storage/Realtime, and never put any database credential in frontend code or browser-delivered files.
5. **Secrets stay out of Git and chat.** Passwords live in the team password manager and in each developer's ignored local `.env` or process environment. Never paste passwords into chat, issues, pull requests, screenshots, source files, `.vscode/` or commit history.

---

## 2. Role model

| Role | Login | Owns objects | Effective privileges | Who uses it |
| --- | --- | --- | --- | --- |
| `postgres` | Yes (admin, not superuser on Supabase) | Project default objects | Project administrator; can create roles and manage objects | Only the designated database admin, and only for setup/role/password management. Never in app config. |
| `tradex_owner` | **No** | All 7 TradeX tables + `schema_migrations` | Full owner rights via membership | Not a login. Used by `tradex_migrator` through `SET LOCAL ROLE` during migrations. |
| `tradex_migrator` | Yes | — (inherits `tradex_owner`) | Member of `tradex_owner`; runs `scripts/db/migrate.py apply`; can create future objects in `public` | Designated migration admin only (one person; e.g. backend integration lead). |
| `tradex_app` | Yes | — | `research_runs`: SELECT, INSERT(objective, universe, timeframe, status), UPDATE(status, context_version); `research_context_snapshots`: SELECT, INSERT. Schema USAGE. No DELETE/TRUNCATE/DDL; cannot read `agent_findings` or `schema_migrations`. | Backend application runtime (API, repositories, `db_test.py`). Member 1 integration and developers running the backend locally against hosted. |
| `tradex_research` | Yes | — | Same table grants as `tradex_app` | Member 2 research service runtime that persists runs/snapshots. |
| `tradex_marketdata` | Yes | — | Schema USAGE + CONNECT only. **No table grants yet.** | Reserved for Member 3 market-data pipeline integration. Do not grant tables until a reviewed migration adds market-data tables. |
| `tradex_ro` | Yes | — | SELECT on all TradeX tables, `schema_migrations`, and future `tradex_owner`-created tables. `default_transaction_read_only = on`. | Any team member for read-only inspection, support, and verifying data counts. Cannot write. |

### 2.1 Operation → grant traceability

| Code / script | Operation | Runtime grant |
| --- | --- | --- |
| `research_repository.create_run` | `INSERT INTO research_runs (objective, universe, timeframe, status)` | `tradex_app` / `tradex_research`: column INSERT on those 4 columns |
| `research_repository.get_run`, list | `SELECT ... FROM research_runs` | SELECT |
| `research_repository` status transitions | `UPDATE research_runs SET status = ..., context_version = ...` with optimistic `WHERE` | column UPDATE on `status`, `context_version` |
| `research_snapshot_repository` | `UPDATE research_runs` + `INSERT INTO research_context_snapshots` in one transaction; read snapshot by `(run_id, context_version)` | SELECT + INSERT on snapshots; SELECT/UPDATE on runs |
| `verify_connectivity.py` (default runtime mode), `db_test.py`, `/db-check` | `SELECT current_database()`, row counts on `research_runs` and `research_context_snapshots` only | Runtime SELECT (within READ ONLY transaction for verify); **never** reads `schema_migrations`, counts the five baseline-only tables, or checks grants |
| `verify_connectivity.py --admin` (aliases `--all`/`--grants`) | Catalog `tradex_owner` membership guard, all 7 table row counts, `schema_migrations` versions, runtime role grant checks | Administrative connection from `TRADEX_ADMIN_DATABASE_URL` only (READ ONLY transaction); connected role must be a catalog member of `tradex_owner`; never falls back to runtime settings |
| `migrate.py` | DDL, advisory lock, `schema_migrations` insert/select | `tradex_migrator` (owns via `tradex_owner`) |

Any new runtime SQL query requires an explicit review of the needed grant in a new migration or grant change; do not broaden existing grants pre-emptively.

---

## 3. Who receives which credential

Assume a three-member team plus one designated database admin. The admin may also be one of the three members (recommended: Member 1 / backend integration lead).

| Credential | Stored where | Known by | Notes |
| --- | --- | --- | --- |
| Supabase account / organization access | Each person's own Supabase account; org owner invites only trusted admins | Organization owner(s) | Enable MFA. Do not share Supabase account passwords. Developers who do not need admin rights do not need org Owner role. |
| `postgres` project database password | Team password manager (admin-only entry) + admin's local password manager | Database admin only | Used only for provisioning/password resets. Rotate immediately if exposed. |
| `tradex_migrator` password | Password manager entry restricted to admins | Database admin (+ backup admin) | Used only for running migrations and (optionally) administrative verification via `TRADEX_ADMIN_DATABASE_URL`; never placed in the application's runtime `DATABASE_URL`. |
| `TRADEX_ADMIN_DATABASE_URL` (separate setting, not another password) | Only in the database admin's ignored local `.env` or a one-command process env when needed | Database admin only | Read **only** by `get_admin_database_config()` / `verify_connectivity.py --admin` (and legacy aliases `--all`/`--grants`). Must use `tradex_migrator.<ref>` (or `postgres.<ref>`) via session pooler port `5432` and pass the catalog `tradex_owner` membership guard. Never used by the app and never falls back to `DATABASE_URL` or `DB_*`. |
| `tradex_app` password | Password manager entry accessible to backend developers | Member 1, backend developers who run the backend | Placed in each developer's ignored `.env` as `DATABASE_URL` (transaction pooler, port 6543). Rotate on offboarding or suspected leak. |
| `tradex_research` password | Password manager entry accessible to Member 2 (and Member 1 as backup) | Member 2, backend developer | Used only for research service runtime persistence; transaction pooler, port 6543. |
| `tradex_marketdata` password | Password manager entry accessible to Member 3 only (and admin) | Member 3 | No table privileges yet, so the credential grants nothing beyond connecting. Issue/rotate when market-data work starts. |
| `tradex_ro` password | Password manager entry accessible to all three members | All three members (and admin) | Read-only inspection. Could also be used by ad-hoc analyst queries; never for app runtime. |
| `tradex_owner` password | None | Nobody | NOLOGIN; cannot have a password. |
| Supabase `service_role` / `anon` keys | Not used by TradeX | Nobody on the team for TradeX | Never distribute, never put in frontend or `.env` for TradeX. |
| Local `DB_PASSWORD` (local PostgreSQL `postgres`) | Each developer's own ignored local `.env` | Individual developer | Local only; unrelated to hosted credentials. |

> **Per-member separation:** Database passwords are role-level, not person-level. If two developers run the same service, they share that service role's password via the password manager and should rotate it when either leaves. Individual accountability on hosted changes comes from personal Supabase accounts and personal Git identities, not from shared service-role passwords. If finer per-person DB audit is required later, add per-person login roles that inherit a group role in a reviewed change; do not silently create extra roles.

---

## 4. Handling rules (do / do not)

### Do
- Store credentials only in a reputable password manager with MFA and a shared team vault.
- Edit the ignored local `.env` directly, or inject credentials as process environment variables for a single command; remove shell variables afterwards.
- Prefer `psql -W` / `\password` interactive prompts for admin work; passwords are not echoed and do not land in shell history or SQL files.
- Keep runtime and administrative database settings separate:
  - app runtime `DATABASE_URL`: `tradex_app.<ref>` (or `tradex_research.<ref>`) through the **transaction pooler**, port `6543`;
  - migrations: `tradex_migrator.<ref>` through the **session pooler**, port `5432` (never the app runtime `DATABASE_URL`);
  - administrative verification: `TRADEX_ADMIN_DATABASE_URL` = `tradex_migrator.<ref>` (or `postgres.<ref>`) through the **session pooler**, port `5432`; used only by `verify_connectivity.py --admin` and aliases, never by the app and never as a fallback for `DATABASE_URL`;
  - one-off admin setup: `postgres.<ref>` through the session pooler / dashboard SQL Editor.
- Percent-encode reserved characters in URL passwords (`@`, `:`, `/`, `?`, `#`, `[`, `]`, `%`, `&`).
- Keep `.env.example` free of real values (only placeholders). Verify with `git status --short` and `git diff --cached` before every commit that no `.env`, dump, key or secret is staged.
- Use `tradex_ro` / the `README`-documented opt-in tests with forced rollback when inspecting data.
- Keep local PostgreSQL running and backed up until hosted verification is signed off.

### Do not
- Do not paste passwords, connection strings with passwords, or API keys into chat/AI prompts, issues, PRs, docs, screenshots or commit messages.
- Do not commit `.env`, `.env.*` (other than `.env.example`), `*.dump`, `*.backup`, `*.sql.gz`, `*.pgpass`, or backup folders.
- Do not use `postgres` (or `tradex_migrator`, or `tradex_owner`) in the application runtime configuration or frontend.
- Do not put database credentials in frontend JavaScript, mobile apps, browser env vars (`VITE_*`, `NEXT_PUBLIC_*`), or any public client.
- Do not create Supabase Auth users, Storage buckets, Edge Functions, Realtime subscriptions, or paid add-ons for TradeX.
- Do not grant `anon`, `authenticated`, `service_role` or `PUBLIC` any privilege on TradeX tables. Do not re-enable Supabase Data API access to them.
- Do not run `02_grants.sql` variations that add `DELETE`, `TRUNCATE`, or ownership to runtime roles.
- Do not create new Supabase projects or push code to `main`.
- Do not run `pg_dump`/`pg_restore` with passwords on the command line.

---

## 5. Onboarding a member

1. Confirm the person's GitHub account is added to the repository with the right access; they clone the repository.
2. They copy `.env.example` to `.env` and fill in local `DB_*` values for local work (or `DATABASE_URL` for hosted runtime once approved).
3. Grant password-manager access only to the entries they need:
   - Member 1 (backend integration): `tradex_app`, `tradex_ro`; plus admin entries if designated database admin.
   - Member 2 (research): `tradex_research`, `tradex_ro`, and `tradex_app` if running the full backend locally.
   - Member 3 (market data): `tradex_marketdata`, `tradex_ro`; do not grant other service passwords.
4. They verify access read-only:
   - `python db_test.py` with their runtime URL (prints only the database name), or
   - `python scripts/db/verify_connectivity.py` (default runtime mode using `DATABASE_URL`/`DB_*`: connectivity plus `research_runs` and `research_context_snapshots` only; never reads `schema_migrations` or inaccessible baseline tables), or
   - `python scripts/db/verify_connectivity.py` with `tradex_ro` for read-only core-table inspection.
   Administrative verification (`--admin`, or aliases `--all`/`--grants`) is only for the designated database admin with `TRADEX_ADMIN_DATABASE_URL` explicitly configured; it refuses to run without it and never falls back to the runtime URL.
5. They confirm `git config user.name` / `user.email` are personal; commits go to `backend-integration`, never `main`.

---

## 6. Password rotation and offboarding

### Rotation (suspected leak, member departure, scheduled hygiene)
Run as admin through `psql` with `-W` (prompted password) and `\password`:

```text
\password tradex_app
\password tradex_research
...
```

Then notify the affected members to update their local ignored `.env`; verify runtime connectivity with `verify_connectivity.py` (default mode) using the runtime role. As database admin, with `TRADEX_ADMIN_DATABASE_URL` explicitly configured, run `verify_connectivity.py --admin` for the full table/migration/grant check; it never falls back to `DATABASE_URL`. Rotation is immediate for new connections; existing pooled sessions may persist briefly, so also terminate sessions if a credential was actually compromised:

```sql
SELECT pg_terminate_backend(pid)
  FROM pg_stat_activity
 WHERE usename = 'tradex_app' AND pid <> pg_backend_pid();
```

(Only on hosted Supabase, after approval; never run on local databases.)

### Offboarding a member
1. Remove their Supabase organization membership (repos and dashboard access).
2. Rotate every database role password they knew (`tradex_app`/`tradex_research`/`tradex_ro`, or all roles if they were admin).
3. Rotate local PostgreSQL passwords if shared.
4. Remove them from the password manager and GitHub repository.
5. Review recent dashboard activity/audit logs where available.

---

## 7. Incident response (leaked secret)

1. **Do not** paste the leaked material into chat or issues.
2. If a hosted database password leaked: rotate it immediately using `\password` as admin; terminate active sessions for that role if compromise is suspected; check `pg_stat_activity` and recent dashboard logs for unexpected use.
3. If the Supabase `postgres` password leaked: ask the project owner to reset it in Project Settings → Database; rotate it in the password manager; review project members.
4. If a Supabase API key (`service_role`, `anon`) was exposed: rotate keys in the dashboard (Project Settings → API) even though TradeX does not use them; confirm `anon`/`authenticated`/`service_role` have no TradeX table grants.
5. If a local `.env` was committed or shared: rotate the local PostgreSQL password too, remove the file from Git (and history if pushed), and confirm `.gitignore` still excludes it.
6. Record what happened, when the secret was rotated, and who updated their local `.env`. Never record the secret itself.

---

## 8. Hosted security verification checklist (status as of 2026-12-24)

Hosted provisioning was completed on 2026-12-24 after explicit user approval (Free plan and region `eu-west-1` confirmed by user). Items marked done were verified read-only against project `wuoqplbcokhuxpexkajx`; **hosted end-to-end runtime `/db-check`/app-flow checks and hosted administrative verification with `TRADEX_ADMIN_DATABASE_URL` are still pending**. The local ignored `.env` now uses `tradex_app.<ref>` via the transaction pooler (user-confirmed 2026-12-24).

- [x] `scripts/db/02_grants.sql` completed as admin (exit 0); all 7 TradeX tables + `schema_migrations` owned by `tradex_owner` (verified 2026-12-24).
- [x] Historical pre-split `verify_connectivity.py --all --grants` exit 0 with all 7 tables `rows=0`, both migrations applied, and: `tradex_app` → select, insert, update (no delete); `tradex_research` → select, insert, update; `tradex_ro` → select; `tradex_marketdata` → none (verified 2026-12-24). Under the current CLI the equivalent is `--admin` with `TRADEX_ADMIN_DATABASE_URL` explicitly configured and the catalog `tradex_owner` membership guard; `--all`/`--grants` are backward-compatible admin aliases. Default mode is now runtime-only (core two tables, never `schema_migrations`).
- [x] Verifier split implemented and covered by offline mocked tests (2026-12-24): default runtime mode succeeds with restricted grants, never queries `schema_migrations`, never counts inaccessible baseline tables and does not check grants; administrative mode refuses (exit 2, no connection) without `TRADEX_ADMIN_DATABASE_URL`, never falls back to `DATABASE_URL`/`DB_*`, fails closed if `tradex_owner` membership cannot be established, and performs full table/migration/grant checks when configured. No hosted database connection was made during this implementation.
- [ ] Hosted default runtime verification (`verify_connectivity.py`) with the configured `tradex_app` `.env`, runtime `/db-check`, and app-flow checks (pending; requires an approved hosted connection).
- [ ] Hosted administrative verification with `TRADEX_ADMIN_DATABASE_URL` explicitly configured (currently unset; admin mode will refuse to run until the database admin configures it separately).
- [x] Admin query against `information_schema.role_table_grants` returned **zero rows** for `anon`, `authenticated`, `service_role` on `public` (verified 2026-12-24). Column-privilege audit also returned none for those roles; `PUBLIC` is absent from every TradeX relation ACL.
- [x] `PUBLIC` has no privileges on TradeX tables; relation ACLs list only `tradex_owner` plus the intended runtime roles (verified 2026-12-24).
- [x] API-role default privileges for objects created by `tradex_owner` and by `postgres` in `public` revoked; Supabase-internal `storage` schema defaults left untouched (verified 2026-12-24).
- [ ] **Remaining role passwords set/verified** for `tradex_migrator`, `tradex_research`, `tradex_marketdata`, `tradex_ro` via admin `psql` `\password` (not re-verified here; `tradex_app` is configured in the local `.env` and user-confirmed). Only the database admin should perform this, never via chat/files.
- [x] **No runtime `DATABASE_URL` uses `postgres`, `tradex_migrator`, or `tradex_owner`.** Non-secret local inspection and user confirmation (2026-12-24): ignored `.env` `DATABASE_URL` uses `tradex_app.<ref>` through the shared pooler on port `6543` with `sslmode=require`; `TRADEX_ADMIN_DATABASE_URL` is unset. Hosted runtime `/db-check` end-to-end remains pending in the item above.
- [x] `.env` is ignored by Git (`git check-ignore -v .env` → `.gitignore:2:.env`); `.env.example` contains placeholders only; no secrets in tracked files.
- [ ] Supabase dashboard organization members are only the intended people; MFA enabled on GitHub and Supabase accounts (user to confirm in dashboard).
- [x] No paid add-ons enabled; plan confirmed Free by user (2026-12-24).
- [ ] Backup schedule exists (Free plan has no automatic backups) and a fresh backup has been taken after any real data exists (no data exists yet in hosted or local TradeX tables).
- [x] Local PostgreSQL still present and untouched.

---

## 9. Local role parity

`scripts/db/01_roles.sql` and `02_grants.sql` are written to be portable between local PostgreSQL and Supabase. They were applied to the **hosted Supabase project on 2026-12-24**. On local PostgreSQL they are **not applied yet**; they were validated in a rolled-back transaction against a scratch database. Applying them to local `tradex_test` / `backend_db` would be a separate approved change; the existing `tradex_test_runner` role and credentials continue to work unchanged.
