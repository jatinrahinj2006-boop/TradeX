"""Opt-in PostgreSQL integration tests for connectivity, CRUD, permissions, transactions.

Two independent gates, both off by default:

1. TRADEX_TEST_POSTGRES=1 with TEST_DB_* (see tests/postgres_support.py)
   Uses the dedicated isolated database tradex_test and role tradex_test_runner,
   forces rollback and never commits. Permission-boundary checks run here.

2. TRADEX_TEST_MIGRATION_URL set to a URL for an EMPTY scratch database whose
   name starts with "tradex_migration_test". It is refused for any other
   database name (including tradex_test and backend_db). The test applies
   app/db/migrations via scripts/db/migrate.py and checks schema, constraints
   and idempotency. Nothing is dropped.

Never point either gate at the only copy of existing data.
"""
from __future__ import annotations

import importlib.util
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

import psycopg

from tests.postgres_support import isolated_connection

ROOT = Path(__file__).resolve().parents[1]


def _load_migrate():
    spec = importlib.util.spec_from_file_location("tradex_migrate_it", ROOT / "scripts" / "db" / "migrate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless(os.getenv("TRADEX_TEST_POSTGRES") == "1", "PostgreSQL opt-in (TRADEX_TEST_POSTGRES)")
class IsolatedPermissionAndCrudTests(unittest.TestCase):
    def setUp(self):
        self.conn = self.enterContext(isolated_connection())

    def test_connectivity_identity_is_verified(self):
        row = self.conn.execute("SELECT current_database(), current_user").fetchone()
        self.assertEqual(row, ("tradex_test", "tradex_test_runner"))
        self.assertEqual(self.conn.execute("SELECT 1").fetchone(), (1,))

    def test_allowed_crud_round_trip_inside_forced_rollback(self):
        row = self.conn.execute(
            """INSERT INTO public.research_runs (objective, universe, timeframe, status)
               VALUES (%s, %s::jsonb, %s, %s)
               RETURNING run_id, status, context_version""",
            ("CRUD test", '["ASSET_A"]', "1d", "CREATED"),
        ).fetchone()
        run_id = row[0]
        updated = self.conn.execute(
            """UPDATE public.research_runs
               SET status = %s, context_version = context_version + 0
               WHERE run_id = %s RETURNING status""",
            ("COLLECTING", run_id),
        ).fetchone()
        self.assertEqual(updated, ("COLLECTING",))
        inserted = self.conn.execute(
            """INSERT INTO public.research_context_snapshots
               (run_id, context_version, schema_version, payload, payload_sha256)
               VALUES (%s, 1, 1, %s, %s) RETURNING run_id""",
            (run_id, b"fixture", bytes(32)),
        ).fetchone()
        self.assertEqual(inserted, (run_id,))
        count = self.conn.execute(
            "SELECT count(*) FROM public.research_context_snapshots WHERE run_id = %s", (run_id,)
        ).fetchone()
        self.assertEqual(count, (1,))

    def test_permission_boundaries_hold(self):
        self.conn.execute(
            """INSERT INTO public.research_runs (objective, universe, timeframe, status)
               VALUES ('boundary', '[]'::jsonb, '1d', 'CREATED')""")
        run_id = self.conn.execute("SELECT run_id FROM public.research_runs LIMIT 1").fetchone()[0]
        denied = [
            ("CREATE TABLE public.should_not_exist (id int)", "create table"),
            ("DELETE FROM public.research_runs WHERE run_id = %s", "delete"),
            ("TRUNCATE public.research_runs", "truncate"),
            ("DROP TABLE public.research_runs", "drop table"),
            ("INSERT INTO public.research_runs (run_id, objective, universe, timeframe, status) "
             "VALUES (gen_random_uuid(), 'x', '[]'::jsonb, '1d', 'CREATED')", "insert explicit run_id"),
            ("UPDATE public.research_runs SET objective = 'changed' WHERE run_id = %s", "update objective"),
            ("UPDATE public.research_context_snapshots SET schema_version = 2 WHERE run_id = %s", "update snapshot"),
            ("DELETE FROM public.research_context_snapshots WHERE run_id = %s", "delete snapshot"),
        ]
        for statement, label in denied:
            with self.subTest(label=label), self.conn.transaction():
                params = (run_id,) if "%s" in statement else None
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    self.conn.execute(statement, params)

    def test_check_constraints_and_foreign_keys_integrity(self):
        with self.conn.transaction(), self.assertRaises(psycopg.errors.CheckViolation):
            self.conn.execute(
                """INSERT INTO public.research_runs (objective, universe, timeframe, status)
                   VALUES ('bad', '[]'::jsonb, '1d', 'NOT_A_STATUS')""")
        with self.conn.transaction(), self.assertRaises(psycopg.errors.ForeignKeyViolation):
            self.conn.execute(
                """INSERT INTO public.research_context_snapshots
                   (run_id, context_version, schema_version, payload, payload_sha256)
                   VALUES ('00000000-0000-0000-0000-000000000000', 1, 1, %s, %s)""",
                (b"fixture", bytes(32)))

    def test_transaction_rollback_discards_work(self):
        with self.conn.transaction(force_rollback=True):
            self.conn.execute(
                """INSERT INTO public.research_runs (objective, universe, timeframe, status)
                   VALUES ('rolled back', '[]'::jsonb, '1d', 'CREATED')""")
        with self.conn.transaction():
            count = self.conn.execute(
                "SELECT count(*) FROM public.research_runs WHERE objective = 'rolled back'"
            ).fetchone()
        self.assertEqual(count, (0,))

    def test_connection_failure_is_sanitized(self):
        marker = "integration-private-marker"
        try:
            with psycopg.connect(host="127.0.0.1", port=1, dbname="tradex_test",
                                 user="tradex_test_runner", password=marker, connect_timeout=1):
                self.fail("Unexpected connection on port 1")
        except psycopg.OperationalError as error:
            self.assertNotIn(marker, str(error).lower())


@unittest.skipUnless(os.getenv("TRADEX_TEST_MIGRATION_URL"), "scratch migration database URL not set")
class ScratchMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.url = os.environ["TRADEX_TEST_MIGRATION_URL"]
        try:
            parts = urlsplit(cls.url)
            dbname = parts.path.lstrip("/")
        except ValueError:
            raise unittest.SkipTest("TRADEX_TEST_MIGRATION_URL is not a valid URL") from None
        if not dbname.startswith("tradex_migration_test"):
            raise unittest.SkipTest("Refusing: scratch database name must start with tradex_migration_test")
        cls.migrate = _load_migrate()
        cls.dbname = dbname

    def test_apply_is_atomic_tracked_and_idempotent(self):
        # Do not clear os.environ here: on Windows removing SystemRoot/PATH
        # breaks name resolution for real (non-mocked) connections.
        with patch.dict(os.environ, {"DATABASE_URL": self.url}):
            with psycopg.connect(self.url, connect_timeout=5) as check:
                existing = check.execute(
                    """SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                       WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')"""
                ).fetchone()[0]
                self.assertEqual(existing, 0, "Scratch database must be empty before migration test")
            self.assertEqual(self.migrate.apply(dry_run=True), 0)
            self.assertEqual(self.migrate.apply(dry_run=False), 0)
            self.assertEqual(self.migrate.apply(dry_run=False), 0)  # all skipped
            self.assertEqual(self.migrate.status(), 0)

            with psycopg.connect(self.url, connect_timeout=5) as conn:
                tables = {row[0] for row in conn.execute(
                    """SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                       WHERE n.nspname = 'public' AND c.relkind = 'r'"""
                ).fetchall()}
                self.assertEqual(tables, {
                    "research_runs", "agent_findings", "strategy_versions", "experiments",
                    "deployments", "trade_outcomes", "research_context_snapshots",
                    "schema_migrations",
                })
                versions = [row[0] for row in conn.execute(
                    "SELECT version FROM public.schema_migrations ORDER BY version").fetchall()]
                self.assertEqual(versions, [path.name for path in self.migrate.migration_files()])
                fks = {row[0] for row in conn.execute(
                    """SELECT con.conname FROM pg_constraint con JOIN pg_class c ON c.oid = con.conrelid
                       JOIN pg_namespace n ON n.oid = c.relnamespace
                       WHERE n.nspname = 'public' AND con.contype = 'f'"""
                ).fetchall()}
                self.assertEqual(fks, {
                    "agent_findings_run_id_fkey", "experiments_strategy_id_strategy_version_fkey",
                    "deployments_strategy_id_strategy_version_fkey", "strategy_versions_strategy_id_parent_version_fkey",
                    "trade_outcomes_deployment_id_fkey", "research_context_snapshots_run_id_fkey",
                })
                # Data integrity on the scratch database only (no rollback needed: it is disposable).
                conn.execute(
                    """INSERT INTO public.research_runs (objective, universe, timeframe, status)
                       VALUES ('scratch', '["ASSET_A"]'::jsonb, '1d', 'CREATED')""")
                conn.commit()


if __name__ == "__main__":
    unittest.main()
