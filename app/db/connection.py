import psycopg

from app.core.config import get_database_config


def get_connection():
    """
    Create a connection to the TradeX PostgreSQL database.
    """
    return psycopg.connect(**get_database_config())