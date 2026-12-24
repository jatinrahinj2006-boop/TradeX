"""PostgreSQL access exclusively for explicitly enabled integration tests."""
from contextlib import contextmanager
import os

import psycopg

DATABASE = "tradex_test"
ROLE = "tradex_test_runner"


class IsolationError(RuntimeError):
    """Never include connection parameters or raw driver errors."""


def _settings():
    if os.getenv("TRADEX_TEST_POSTGRES") != "1":
        raise IsolationError("PostgreSQL tests require explicit opt-in")
    keys = ("HOST", "PORT", "NAME", "USER", "PASSWORD")
    values = {key: os.getenv(f"TEST_DB_{key}", "") for key in keys}
    if any(not value.strip() or "\x00" in value for value in values.values()):
        raise IsolationError("Missing or invalid TEST_DB_* configuration")
    if values["NAME"] != DATABASE or values["USER"] != ROLE:
        raise IsolationError("Unexpected test database or role")
    if os.getenv("DB_USER") == ROLE or os.getenv("DB_PASSWORD") == values["PASSWORD"]:
        raise IsolationError("Test credentials must be distinct from application credentials")
    port = values["PORT"]
    if not (port.isascii() and port.isdecimal() and len(port) <= 5 and 1 <= int(port) <= 65535):
        raise IsolationError("Invalid TEST_DB_PORT")
    return dict(host=values["HOST"], port=int(port), dbname=DATABASE, user=ROLE,
                password=values["PASSWORD"], connect_timeout=5)


@contextmanager
def isolated_connection(*, read_only=False):
    """Own a fresh connection and verify identity inside its rollback boundary."""
    try:
        with psycopg.connect(**_settings()) as connection:
            connection.read_only = read_only
            with connection.transaction(force_rollback=True):
                identity = connection.execute(
                    "SELECT pg_catalog.current_database(), session_user, current_user"
                ).fetchone()
                if identity != (DATABASE, ROLE, ROLE):
                    raise IsolationError("Test database identity check failed")
                yield connection
    except (psycopg.Error, ValueError, OSError):
        raise IsolationError("Isolated PostgreSQL operation failed") from None
