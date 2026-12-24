"""Read-only connectivity and schema verification for TradeX PostgreSQL.

Two verification modes:

Runtime (default):
    python scripts/db/verify_connectivity.py
    Uses DATABASE_URL (or the local DB_* fallback), like the application, for
    example tradex_app through the Supabase transaction pooler. Verifies
    connectivity and only the two core tables research_runs and
    research_context_snapshots (existence, accessibility and row counts). It
    never reads schema_migrations, never reads or counts the other baseline
    tables, and never inspects role grants.

Administrative:
    python scripts/db/verify_connectivity.py --admin
    Uses TRADEX_ADMIN_DATABASE_URL exclusively and never falls back to
    DATABASE_URL or DB_*. Verifies all seven schema tables, schema_migrations
    and its applied versions, and runtime role grants. The connected role must
    be a verified member of tradex_owner (or the check fails closed).
    --all and --grants are kept as backward-compatible aliases for --admin and
    require the same explicit administrative configuration.

Works against a local database or a hosted Supabase database (either shared
pooler mode). Both modes use a READ ONLY transaction, never change data,
schema or roles, and never print connection strings, hosts, passwords or
other credentials.

Exit codes: 0 = check passed, 1 = check failed or database error,
2 = configuration error or administrative access refused.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import psycopg  # noqa: E402

from app.core.config import (  # noqa: E402
    ConfigurationError,
    get_admin_database_config,
    get_database_config,
)

CORE_TABLES = ("research_runs", "research_context_snapshots")
BASELINE_TABLES = (
    "research_runs",
    "agent_findings",
    "strategy_versions",
    "experiments",
    "deployments",
    "trade_outcomes",
)
ALL_TABLES = tuple(dict.fromkeys(BASELINE_TABLES + CORE_TABLES))
TRACKING_TABLE = "schema_migrations"
RUNTIME_ROLES = ("tradex_app", "tradex_research", "tradex_marketdata", "tradex_ro")
ADMIN_OWNER_ROLE = "tradex_owner"


class AdministrativeAccessError(Exception):
    """Administrative verification was refused without exposing connection data."""


def _safe_error(error: psycopg.Error) -> str:
    """Return a short server-side error description without connection data."""
    diag = getattr(error, "diag", None)
    parts = [type(error).__name__]
    sqlstate = getattr(diag, "sqlstate", None) or getattr(error, "sqlstate", None)
    if sqlstate:
        parts.append(f"sqlstate={sqlstate}")
    primary = getattr(diag, "message_primary", None)
    if primary:
        parts.append(str(primary))
    return ": ".join(parts)


def _connect(config: dict[str, str | int], application_name: str) -> psycopg.Connection:
    return psycopg.connect(
        **config,
        connect_timeout=5,
        prepare_threshold=None,
        application_name=application_name,
    )


def _print_identity(connection: psycopg.Connection) -> None:
    row = connection.execute(
        "SELECT current_database(), current_user, version()"
    ).fetchone()
    database, user, version = row
    print(f"Connected: database={database} user={user}")
    print(f"Server: {version.split(',')[0]}")


def _existing_tables(connection: psycopg.Connection, names: tuple[str, ...] | None = None) -> set[str]:
    if names is None:
        rows = connection.execute(
            """SELECT c.relname
                 FROM pg_class c
                 JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')"""
        ).fetchall()
    else:
        placeholders = ", ".join(["%s::name"] * len(names))
        rows = connection.execute(
            f"""SELECT c.relname
                  FROM pg_class c
                  JOIN pg_namespace n ON n.oid = c.relnamespace
                 WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
                   AND c.relname IN ({placeholders})""",
            tuple(names),
        ).fetchall()
    return {row[0] for row in rows}


def _require_owner_membership(connection: psycopg.Connection) -> None:
    """Fail closed unless the connected role is a verified tradex_owner member.

    The database catalog is authoritative: no username is assumed to be a
    member. A missing tradex_owner role or a false membership result refuses
    administrative verification with a sanitized error.
    """
    row = connection.execute(
        """SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = %s::name),
                  EXISTS (
                      SELECT 1
                        FROM pg_roles
                       WHERE rolname = %s::name
                         AND pg_has_role(current_user, rolname, 'MEMBER')
                  )""",
        (ADMIN_OWNER_ROLE, ADMIN_OWNER_ROLE),
    ).fetchone()
    owner_exists = bool(row and row[0])
    is_member = bool(row and row[1])
    if not owner_exists:
        raise AdministrativeAccessError(
            "role tradex_owner does not exist; owner membership cannot be established"
        )
    if not is_member:
        raise AdministrativeAccessError(
            "the connected role is not a member of tradex_owner"
        )


def _print_runtime_grants(connection: psycopg.Connection, existing: set[str]) -> None:
    print("Runtime role grants:")
    for role in RUNTIME_ROLES:
        exists = connection.execute(
            "SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = %s::name)",
            (role,),
        ).fetchone()[0]
        if not exists:
            print(f"  {role}: role not created")
            continue
        privileges = []
        if "research_runs" in existing:
            checks = (
                ("select", "SELECT has_table_privilege(%s::name, 'public.research_runs', 'SELECT')"),
                ("insert", "SELECT has_column_privilege(%s::name, 'public.research_runs', 'objective', 'INSERT')"),
                ("update", "SELECT has_column_privilege(%s::name, 'public.research_runs', 'status', 'UPDATE')"),
                ("delete", "SELECT has_table_privilege(%s::name, 'public.research_runs', 'DELETE')"),
            )
            for label, sql in checks:
                if connection.execute(sql, (role,)).fetchone()[0]:
                    privileges.append(label)
        print(f"  {role}: {', '.join(privileges) or 'none'} on research_runs")


def verify_runtime() -> int:
    """Verify connectivity and core tables using the runtime connection only."""
    with _connect(get_database_config(), "tradex-verify-runtime") as connection:
        with connection.transaction():
            connection.execute("SET TRANSACTION READ ONLY")

            _print_identity(connection)
            print("Mode: runtime (connectivity and core tables only)")

            existing = _existing_tables(connection, CORE_TABLES)
            ok = True
            print("Required tables:")
            for table in CORE_TABLES:
                if table not in existing:
                    print(f"  MISSING  public.{table}")
                    ok = False
                    continue
                count = connection.execute(
                    f'SELECT count(*) FROM public."{table}"'
                ).fetchone()[0]
                print(f"  present  public.{table} rows={count}")
            return 0 if ok else 1


def verify_admin() -> int:
    """Verify all schema tables, migrations and grants using an admin connection."""
    config = get_admin_database_config()
    with _connect(config, "tradex-verify-admin") as connection:
        with connection.transaction():
            connection.execute("SET TRANSACTION READ ONLY")

            _require_owner_membership(connection)
            _print_identity(connection)
            print("Mode: administrative (all seven tables, migration tracking, runtime role grants)")

            existing = _existing_tables(connection)
            ok = True
            print("Required tables:")
            for table in ALL_TABLES:
                if table not in existing:
                    print(f"  MISSING  public.{table}")
                    ok = False
                    continue
                count = connection.execute(
                    f'SELECT count(*) FROM public."{table}"'
                ).fetchone()[0]
                print(f"  present  public.{table} rows={count}")

            known = set(ALL_TABLES) | {TRACKING_TABLE}
            extra = sorted(existing - known)
            if extra:
                print("Other public tables: " + ", ".join(extra))

            present_tracking = TRACKING_TABLE in existing
            print(f"Migration tracking ({TRACKING_TABLE}): "
                  f"{'present' if present_tracking else 'absent'}")
            if not present_tracking:
                ok = False
            else:
                versions = connection.execute(
                    f"SELECT version FROM public.{TRACKING_TABLE} ORDER BY version"
                ).fetchall()
                if not versions:
                    print("  (no applied migrations)")
                    ok = False
                for (version_name,) in versions:
                    print(f"  applied  {version_name}")

            _print_runtime_grants(connection, existing)
            return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Read-only TradeX database verification. Default: runtime verification "
            "using DATABASE_URL/DB_* (connectivity and core tables only). "
            "--admin: full administrative verification using TRADEX_ADMIN_DATABASE_URL only."
        ),
        epilog=(
            "Runtime mode never reads schema_migrations or inaccessible baseline tables. "
            "Administrative mode requires TRADEX_ADMIN_DATABASE_URL, never falls back to "
            "DATABASE_URL/DB_*, and requires the connected role to be a verified member "
            "of tradex_owner. --all and --grants are backward-compatible aliases for --admin."
        ),
    )
    parser.add_argument(
        "--admin",
        action="store_true",
        help=(
            "run full administrative verification using TRADEX_ADMIN_DATABASE_URL only "
            "(all seven tables, schema_migrations versions, runtime role grants)"
        ),
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="backward-compatible administrative alias for --admin (requires TRADEX_ADMIN_DATABASE_URL)",
    )
    parser.add_argument(
        "--grants",
        action="store_true",
        help="backward-compatible administrative alias for --admin (requires TRADEX_ADMIN_DATABASE_URL)",
    )
    args = parser.parse_args(argv)
    try:
        if args.admin or args.all or args.grants:
            return verify_admin()
        return verify_runtime()
    except AdministrativeAccessError as error:
        print(f"Administrative verification refused: {error}")
        return 2
    except ConfigurationError as error:
        print(f"Configuration error: {error}")
        return 2
    except psycopg.Error as error:
        print(f"Database check failed: {_safe_error(error)}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
