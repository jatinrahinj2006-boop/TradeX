import psycopg

from app.core.config import ConfigurationError, get_database_config


class DatabaseUnavailable(Exception):
    """A database check failed without exposing connection details."""


def get_connection() -> psycopg.Connection:
    return psycopg.connect(**get_database_config(), connect_timeout=5)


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
