"""Insert-only research snapshots and exact active-version reads."""
from contextlib import contextmanager
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from app.core.config import ConfigurationError
from app.db.connection import DatabaseUnavailable, get_connection
from app.repositories import research_repository as runs
from app.schemas.research import ResearchRun
from app.schemas.research_snapshot import (
    ResearchContextSnapshot, ResearchSnapshotInvalid, ResearchSnapshotNotFound,
    StoredResearchSnapshot, deserialize_snapshot, serialize_snapshot, snapshot_digest,
)
from app.services.research_service import RunNotFound
from app.workflows.state_machine import InvalidTransition, RunStatus


@contextmanager
def _connection():
    try:
        with get_connection() as connection:
            yield connection
    except psycopg.errors.UniqueViolation:
        raise runs.ResearchConflict("Snapshot already exists") from None
    except (ConfigurationError, psycopg.Error):
        raise DatabaseUnavailable() from None


def save_and_transition(run: ResearchRun, snapshot: ResearchContextSnapshot) -> ResearchRun:
    if run.status != RunStatus.COLLECTING:
        raise InvalidTransition("Snapshot requires a collecting run")
    payload = serialize_snapshot(snapshot)
    digest = snapshot_digest(payload)
    # Validate the exact bytes to be inserted, including unchecked model copies.
    restored = deserialize_snapshot(payload, digest, schema_version=snapshot.schema_version)
    if restored != snapshot or not restored.matches_run(run):
        raise ResearchSnapshotInvalid("Snapshot differs from input or collecting run")
    with _connection() as connection:
        # Explicit transaction also gives the isolated test harness a savepoint.
        with connection.transaction():
            updated = runs.transition(run, RunStatus.RESEARCHING, connection=connection)
            if updated != run.model_copy(update={"status": RunStatus.RESEARCHING}):
                raise runs.ResearchConflict("Research scope changed")
            cursor = connection.execute(
                """INSERT INTO public.research_context_snapshots
                   (run_id, context_version, schema_version, payload, payload_sha256)
                   VALUES (%s, %s, %s, %s, %s)""",
                (run.run_id, run.context_version, snapshot.schema_version, payload, digest),
            )
            if cursor.rowcount != 1:
                raise runs.ResearchConflict("Snapshot was not inserted")
    return updated


def get_snapshot(run_id: UUID, expected_context_version: int) -> StoredResearchSnapshot:
    if type(expected_context_version) is not int or expected_context_version < 1:
        raise ValueError("Expected context version must be a positive integer")
    with _connection() as connection:
        with connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """SELECT r.run_id, r.objective, r.universe, r.timeframe, r.started_at,
                          r.status, r.context_version, s.schema_version, s.payload,
                          s.payload_sha256, s.created_at
                   FROM public.research_runs AS r
                   LEFT JOIN public.research_context_snapshots AS s
                     ON s.run_id = r.run_id AND s.context_version = r.context_version
                    AND s.context_version = %s
                   WHERE r.run_id = %s""",
                (expected_context_version, run_id),
            )
            row = cursor.fetchone()
    if row is None:
        raise RunNotFound()
    run = ResearchRun.model_validate(row)
    if run.run_id != run_id or run.context_version != expected_context_version:
        raise runs.ResearchConflict("Research context version changed")
    if run.status != RunStatus.RESEARCHING:
        raise InvalidTransition("Recovery requires an active researching run")
    if row["schema_version"] is None:
        raise ResearchSnapshotNotFound("No snapshot for the active version")
    return StoredResearchSnapshot(run, row["schema_version"], row["payload"],
                                  row["payload_sha256"], row["created_at"])
