import psycopg

from app.core.config import ConfigurationError, get_database_config


class DatabaseUnavailable(Exception):
    """A database check failed without exposing connection details."""


def get_connection() -> psycopg.Connection:
    # One short-lived connection per operation; hosted pooling is provided by
    # Supabase Supavisor. prepare_threshold=None keeps transaction-mode pooling
    # (port 6543) safe, where server-side prepared statements are not supported.
    config = get_database_config()
    return psycopg.connect(
        **config,
        connect_timeout=5,
        prepare_threshold=None,
        application_name="tradex-backend",
    )


def check_database() -> str:
    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT current_database();")
                row = cursor.fetchone()
                if not row or not row[0]:
                    raise DatabaseUnavailable()
                return row[0]
    except (ConfigurationError, psycopg.Error):
        raise DatabaseUnavailable() from None
