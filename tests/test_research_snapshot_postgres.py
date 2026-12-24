"""Opt-in savepoint tests. Never commit fixtures or provision a database here."""
from contextlib import nullcontext
import os
import unittest
from unittest.mock import patch
from uuid import UUID

import psycopg

from app.data.acquisition import DataAcquisitionError
from app.data.providers.sample import build_sample_registry
from app.repositories import research_repository as runs, research_snapshot_repository as snapshots
from app.schemas.research import ResearchRunCreate
from app.schemas.research_snapshot import ResearchSnapshotNotFound
from app.services.research_data_orchestrator import collect_and_prepare_research_data
from app.services.research_data_service import recover_research_data
from app.workflows.state_machine import InvalidTransition, RunStatus as S
from tests.postgres_support import isolated_connection
from tests.test_acquisition import sample_request
from tests.test_sample_providers import ASSETS


def prepare_sample(connection, run_id, version=1):
    with patch.object(snapshots, "get_connection", side_effect=lambda: nullcontext(connection)):
        return collect_and_prepare_research_data(
            run_id, sample_request(), expected_context_version=version, registry=build_sample_registry(),
        )


@unittest.skipUnless(os.getenv("TRADEX_TEST_POSTGRES") == "1", "PostgreSQL opt-in")
class SnapshotPostgresTests(unittest.TestCase):
    def setUp(self):
        conn = self.conn = self.enterContext(isolated_connection())
        self.enterContext(patch("psycopg.connect", side_effect=AssertionError("Unexpected connection")))
        for module in (runs, snapshots):
            self.enterContext(patch.object(module, "get_connection", side_effect=lambda: nullcontext(conn)))
        run = runs.create(ResearchRunCreate(objective="Snapshot test", universe=list(ASSETS), timeframe="1d"))
        self.run = runs.transition(run, S.COLLECTING)
        self.key = run.run_id

    def test_migration_installed(self):
        # Provisioned manually by the owner. The test role has no DDL permissions.
        cursor = self.conn.execute("SELECT * FROM public.research_context_snapshots LIMIT 0")
        self.assertEqual({c.name for c in cursor.description},
                         {"run_id", "context_version", "schema_version", "payload",
                          "payload_sha256", "created_at"})

    def test_round_trip_and_transition(self):
        result = prepare_sample(self.conn, self.key)
        self.assertEqual(runs.get(self.key).status, S.RESEARCHING)
        self.assertEqual(recover_research_data(self.key, expected_context_version=1), result)

    def test_created_to_researching_and_recovery(self):
        run = runs.create(ResearchRunCreate(objective="New run", universe=list(ASSETS), timeframe="1d"))
        prepared = prepare_sample(self.conn, run.run_id)
        with self.assertRaises(InvalidTransition):
            prepare_sample(self.conn, run.run_id)
        self.assertEqual(recover_research_data(run.run_id, expected_context_version=1), prepared)

    def test_failed_attempts_leave_no_snapshot_then_retry(self):
        registry = build_sample_registry()
        with self.assertRaises(DataAcquisitionError):
            collect_and_prepare_research_data(
                self.key, sample_request(portfolio_reference="UNKNOWN"),
                expected_context_version=1, registry=registry,
            )
        result = collect_and_prepare_research_data(
            self.key, sample_request(indicators=["MISSING"]), expected_context_version=1,
            registry=registry,
        )
        self.assertIsNone(result.context)
        self.assertEqual(runs.get(self.key), self.run)
        count = self.conn.execute(
            "SELECT count(*) FROM public.research_context_snapshots WHERE run_id = %s", (self.key,)
        ).fetchone()
        self.assertEqual(count, (0,))
        self.assertIsNotNone(prepare_sample(self.conn, self.key).context)

    def test_duplicate_insert_rolls_back_transition(self):
        self.conn.execute(
            """INSERT INTO public.research_context_snapshots
               (run_id, context_version, schema_version, payload, payload_sha256)
               VALUES (%s, 1, 1, %s, %s)""", (self.key, b"fixture", bytes(32)))
        with self.assertRaises(runs.ResearchConflict):
            prepare_sample(self.conn, self.key)
        self.assertEqual(runs.get(self.key), self.run)

    def test_foreign_key(self):
        with self.assertRaises(psycopg.errors.ForeignKeyViolation), self.conn.transaction():
            self.conn.execute(
                """INSERT INTO public.research_context_snapshots
                   (run_id, context_version, schema_version, payload, payload_sha256)
                   VALUES (%s, 1, 1, %s, %s)""", (UUID(int=0), b"fixture", bytes(32)))

    def test_previous_snapshot_retained_but_blocked(self):
        prepare_sample(self.conn, self.key)
        for target in (S.SYNTHESISING, S.REVISE, S.COLLECTING):
            runs.transition(runs.get(self.key), target)
        second = prepare_sample(self.conn, self.key, 2)
        with self.assertRaises(runs.ResearchConflict):
            recover_research_data(self.key, expected_context_version=1)
        self.assertEqual(recover_research_data(self.key, expected_context_version=2), second)
        versions = self.conn.execute(
            """SELECT context_version FROM public.research_context_snapshots
               WHERE run_id = %s ORDER BY context_version""", (self.key,)).fetchall()
        self.assertEqual(versions, [(1,), (2,)])

    def test_legacy_missing_snapshot(self):
        # Simulate a historical row that predates snapshot persistence.
        runs.transition(self.run, S.RESEARCHING)
        with self.assertRaises(ResearchSnapshotNotFound):
            recover_research_data(self.key, expected_context_version=1)

    def test_independent_cleanup_check(self):
        prepare_sample(self.conn, self.key)
        self.doCleanups()  # Close the verified connection and force outer rollback first.
        with isolated_connection(read_only=True) as verifier:
            self.assertIsNot(verifier, self.conn)
            for table in ("research_runs", "research_context_snapshots"):
                row = verifier.execute(
                    f"SELECT count(*) FROM public.{table} WHERE run_id = %s", (self.key,)).fetchone()
                self.assertEqual(row, (0,))
