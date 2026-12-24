from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.core.config import ConfigurationError
from app.db.connection import DatabaseUnavailable, get_connection
from app.schemas.research import ResearchRun, ResearchRunCreate
from app.workflows.state_machine import RunStatus, validate_transition

_COLUMNS = "run_id, objective, universe, timeframe, started_at, status, context_version"


class ResearchConflict(Exception):
    """The expected state or context version is no longer current."""


def _on_connection(connection: psycopg.Connection, sql: str, params: tuple) -> ResearchRun | None:
    with connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute(sql, params)
        row = cursor.fetchone()
        return ResearchRun.model_validate(row) if row is not None else None


def _query(sql: str, params: tuple) -> ResearchRun | None:
    try:
        with get_connection() as connection:
            return _on_connection(connection, sql, params)
    except psycopg.errors.UniqueViolation:
        raise ResearchConflict() from None
    except (ConfigurationError, psycopg.OperationalError, psycopg.InterfaceError):
        raise DatabaseUnavailable() from None


def create(request: ResearchRunCreate) -> ResearchRun:
    # PostgreSQL generates the UUID, timestamp and initial context version.
    run = _query(
        f"""INSERT INTO public.research_runs (objective, universe, timeframe, status)
            VALUES (%s, %s, %s, %s) RETURNING {_COLUMNS}""",
        (request.objective, Jsonb(request.universe), request.timeframe, RunStatus.CREATED.value),
    )
    if run is None:
        raise RuntimeError("Insert did not return a research run")
    return run


def get(run_id: UUID) -> ResearchRun | None:
    return _query(f"SELECT {_COLUMNS} FROM public.research_runs WHERE run_id = %s", (run_id,))


def transition(
    run: ResearchRun, target: RunStatus, *, connection: psycopg.Connection | None = None,
) -> ResearchRun:
    """An injected connection belongs to the caller's transaction."""
    validate_transition(run.status, target)
    # Match both fields so a stale worker cannot overwrite a later revision.
    sql = f"""UPDATE public.research_runs
            SET status = %s, context_version = context_version + %s
            WHERE run_id = %s AND status = %s AND context_version = %s
            RETURNING {_COLUMNS}"""
    params = (target.value, int(run.status == RunStatus.REVISE), run.run_id,
              run.status.value, run.context_version)
    updated = (_query(sql, params) if connection is None
               else _on_connection(connection, sql, params))
    if updated is None:
        raise ResearchConflict()
    return updated
