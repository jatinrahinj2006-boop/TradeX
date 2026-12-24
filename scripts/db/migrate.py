"""TradeX PostgreSQL migration runner.

Run from the repository root with the project virtual environment:

    python scripts/db/migrate.py status
    python scripts/db/migrate.py apply --dry-run
    python scripts/db/migrate.py apply
    python scripts/db/migrate.py mark --confirm 000_baseline_core_schema.sql ...

Connection settings come from DATABASE_URL or the existing DB_* variables via
app.core.config.get_database_config(), so credentials never appear on the
command line or in output. Migrations live in app/db/migrations/*.sql and are
applied once each in filename order, one transaction per file. Applied
versions and SHA-256 checksums are stored in public.schema_migrations so a
changed or re-run migration is detected instead of silently re-applied.

When the NOLOGIN role tradex_owner exists and the connected role is a member
of it, each migration transaction runs SET LOCAL ROLE tradex_owner so new
objects are owned by the owner role rather than by an individual login.
"""
from __future__ import annotations

import argparse
import hashlib
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import psycopg  # noqa: E402

from app.core.config import ConfigurationError, get_database_config  # noqa: E402

MIGRATIONS_DIR = ROOT / "app" / "db" / "migrations"
OWNER_ROLE = "tradex_owner"
LOCK_NAME = "tradex:schema_migrations"
TRACKING_TABLE = "public.schema_migrations"

CREATE_TRACKING = """
CREATE TABLE IF NOT EXISTS public.schema_migrations (
    version TEXT PRIMARY KEY,
    checksum_sha256 TEXT NOT NULL CHECK (checksum_sha256 ~ '^[0-9a-f]{64}$'),
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    applied_by TEXT NOT NULL DEFAULT CURRENT_USER,
    execution_ms INTEGER NOT NULL CHECK (execution_ms >= 0)
)
"""


def migration_files() -> list[Path]:
    return sorted(MIGRATIONS_DIR.glob("*.sql"), key=lambda path: path.name)


def checksum(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _connect() -> psycopg.Connection:
    return psycopg.connect(
        **get_database_config(),
        connect_timeout=5,
        prepare_threshold=None,
        application_name="tradex-migrate",
    )


def _describe_target() -> str:
    config = get_database_config()
    return f"{config['host']}:{config['port']}/{config['dbname']} as {config['user']}"


def _tracking_exists(connection: psycopg.Connection) -> bool:
    row = connection.execute(
        "SELECT to_regclass(%s) IS NOT NULL", (TRACKING_TABLE,)
    ).fetchone()
    return bool(row and row[0])


def _applied(connection: psycopg.Connection) -> dict[str, str]:
    if not _tracking_exists(connection):
        return {}
    rows = connection.execute(
        "SELECT version, checksum_sha256 FROM public.schema_migrations"
    ).fetchall()
    return {version: digest for version, digest in rows}


def _enter_owner_role(connection: psycopg.Connection) -> None:
    row = connection.execute(
        """SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = %s)
                  AND pg_has_role(current_user, %s, 'MEMBER')""",
        (OWNER_ROLE, OWNER_ROLE),
    ).fetchone()
    if row and row[0]:
        connection.execute(f'SET LOCAL ROLE "{OWNER_ROLE}"')


def _server_message(error: psycopg.Error) -> str:
    primary = getattr(getattr(error, "diag", None), "message_primary", None)
    return primary or type(error).__name__


def status() -> int:
    files = migration_files()
    with _connect() as connection:
        applied = _applied(connection)
        print(f"Target: {_describe_target()}")
        print(f"Tracking table: {'present' if _tracking_exists(connection) else 'absent'}")
        mismatched = False
        for path in files:
            digest = checksum(path)
            if path.name not in applied:
                state = "pending"
            elif applied[path.name] != digest:
                state = "CHECKSUM MISMATCH"
                mismatched = True
            else:
                state = "applied"
            print(f"  {state:<17} {path.name}")
        for version in sorted(set(applied) - {path.name for path in files}):
            print(f"  recorded-missing  {version}")
        return 1 if mismatched else 0


def apply(dry_run: bool) -> int:
    files = migration_files()
    if not files:
        print(f"No migration files found in {MIGRATIONS_DIR}")
        return 1
    with _connect() as connection:
        print(f"Target: {_describe_target()}")
        if not dry_run:
            with connection.transaction():
                _enter_owner_role(connection)
                connection.execute(CREATE_TRACKING)
        applied = _applied(connection)
        for path in files:
            digest = checksum(path)
            if path.name in applied:
                if applied[path.name] != digest:
                    print(f"ERROR: {path.name} changed after it was applied (checksum mismatch)")
                    return 1
                print(f"  skip     {path.name} (already applied)")
                continue
            if dry_run:
                print(f"  pending  {path.name} (dry run, nothing executed)")
                continue
            started = time.perf_counter()
            try:
                with connection.transaction():
                    connection.execute(
                        "SELECT pg_advisory_xact_lock(hashtext(%s))", (LOCK_NAME,)
                    )
                    current = connection.execute(
                        "SELECT checksum_sha256 FROM public.schema_migrations WHERE version = %s",
                        (path.name,),
                    ).fetchone()
                    if current is not None:
                        if current[0] != digest:
                            raise RuntimeError("checksum mismatch after lock")
                        print(f"  skip     {path.name} (applied by another session)")
                        continue
                    _enter_owner_role(connection)
                    connection.execute(path.read_text(encoding="utf-8"))
                    elapsed_ms = int((time.perf_counter() - started) * 1000)
                    connection.execute(
                        """INSERT INTO public.schema_migrations
                               (version, checksum_sha256, execution_ms)
                           VALUES (%s, %s, %s)""",
                        (path.name, digest, elapsed_ms),
                    )
                print(f"  applied  {path.name} ({elapsed_ms} ms)")
            except (psycopg.Error, RuntimeError) as error:
                detail = _server_message(error) if isinstance(error, psycopg.Error) else str(error)
                print(f"  FAILED   {path.name}: {detail}")
                print("  Transaction rolled back. No later migration was attempted.")
                return 1
        if not dry_run:
            applied = _applied(connection)
            remaining = [path.name for path in files if path.name not in applied]
            print("All migrations applied." if not remaining else f"Pending: {', '.join(remaining)}")
        return 0


def mark(names: list[str]) -> int:
    known = {path.name: path for path in migration_files()}
    unknown = [name for name in names if name not in known]
    if unknown:
        print(f"ERROR: unknown migration file(s): {', '.join(unknown)}")
        return 1
    with _connect() as connection:
        print(f"Target: {_describe_target()}")
        with connection.transaction():
            _enter_owner_role(connection)
            connection.execute(CREATE_TRACKING)
            for name in names:
                digest = checksum(known[name])
                row = connection.execute(
                    "SELECT checksum_sha256 FROM public.schema_migrations WHERE version = %s",
                    (name,),
                ).fetchone()
                if row is not None:
                    if row[0] != digest:
                        print(f"ERROR: {name} is recorded with a different checksum")
                        return 1
                    print(f"  already marked  {name}")
                    continue
                connection.execute(
                    """INSERT INTO public.schema_migrations
                           (version, checksum_sha256, execution_ms)
                       VALUES (%s, %s, 0)""",
                    (name, digest),
                )
                print(f"  marked   {name} (recorded without executing SQL)")
        print("Only mark migrations whose objects were verified to already exist.")
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TradeX PostgreSQL migration runner")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="show applied and pending migrations (read-only)")
    apply_parser = sub.add_parser("apply", help="apply pending migrations in order")
    apply_parser.add_argument("--dry-run", action="store_true",
                              help="list what would be applied without executing SQL")
    mark_parser = sub.add_parser("mark", help="record already-existing migrations (no SQL run)")
    mark_parser.add_argument("--confirm", action="store_true",
                             help="required acknowledgement that the schema already matches")
    mark_parser.add_argument("names", nargs="+", help="migration file names, e.g. 001_...sql")
    args = parser.parse_args(argv)

    try:
        if args.command == "status":
            return status()
        if args.command == "apply":
            return apply(args.dry_run)
        if args.command == "mark":
            if not args.confirm:
                print("Refusing to mark without --confirm.")
                return 2
            return mark(args.names)
    except ConfigurationError as error:
        print(f"Configuration error: {error}")
        return 2
    except psycopg.Error as error:
        print(f"Database error: {_server_message(error)}")
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
