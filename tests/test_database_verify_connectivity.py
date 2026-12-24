"""Offline tests for runtime vs administrative database verification.

These tests use fake psycopg connections and never contact a database. They
assert that the default runtime verifier only touches the two core tables and
never reads schema_migrations or inaccessible baseline tables, while
administrative verification requires an explicit admin URL and verifies owner
membership in the catalog before running full read-only checks.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import re
import unittest
from pathlib import Path
from unittest.mock import patch

import psycopg

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "db" / "verify_connectivity.py"

RUNTIME_URL = (
    "postgresql://tradex_app.wuoqplbcokhuxpexkajx:runtime-secret-marker@"
    "aws-1-eu-west-1.pooler.supabase.com:6543/postgres?sslmode=require"
)
ADMIN_URL = (
    "postgresql://tradex_migrator.wuoqplbcokhuxpexkajx:admin-secret-marker@"
    "aws-1-eu-west-1.pooler.supabase.com:5432/postgres?sslmode=require"
)
ALL_TABLE_NAMES = (
    "research_runs",
    "agent_findings",
    "strategy_versions",
    "experiments",
    "deployments",
    "trade_outcomes",
    "research_context_snapshots",
)
INACCESSIBLE_TO_RUNTIME = (
    "schema_migrations",
    "agent_findings",
    "strategy_versions",
    "experiments",
    "deployments",
    "trade_outcomes",
)


def load_verifier():
    spec = importlib.util.spec_from_file_location("tradex_verify_it", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeResult:
    def __init__(self, rows=None):
        self._rows = list(rows or [])

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class FakeTransaction:
    def __init__(self, connection):
        self.connection = connection

    def __enter__(self):
        return self.connection

    def __exit__(self, exc_type, exc, traceback):
        return False


class FakeConnection:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def transaction(self):
        return FakeTransaction(self)

    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        return self.handler(self, sql, params)


def normalized(sql: str) -> str:
    return " ".join(sql.split())


def runtime_handler(connection, sql, params):
    text = normalized(sql)
    if text == "SET TRANSACTION READ ONLY":
        return FakeResult()
    if text.startswith("SELECT current_database(), current_user, version()"):
        return FakeResult([("postgres", "tradex_app", "PostgreSQL 17.12 on aarch64, server")])
    if text.startswith("SELECT c.relname") and "FROM pg_class c" in text:
        if params is not None and any(name in INACCESSIBLE_TO_RUNTIME for name in params):
            raise AssertionError("runtime catalog query referenced inaccessible objects")
        return FakeResult([("research_runs",), ("research_context_snapshots",)])
    match = re.fullmatch(r'SELECT count\(\*\) FROM public\."([a-z_]+)"', text)
    if match:
        table = match.group(1)
        if table in INACCESSIBLE_TO_RUNTIME:
            raise psycopg.errors.InsufficientPrivilege("permission denied")
        return FakeResult([(3 if table == "research_runs" else 2,)])
    if any(name in text for name in INACCESSIBLE_TO_RUNTIME):
        raise psycopg.errors.InsufficientPrivilege("permission denied")
    raise AssertionError(f"Unexpected runtime SQL: {text}")


def admin_handler(connection, sql, params):
    text = normalized(sql)
    if text == "SET TRANSACTION READ ONLY":
        return FakeResult()
    if text.startswith("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = %s::name), EXISTS ("):
        return FakeResult([(True, True)])
    if text.startswith("SELECT current_database(), current_user, version()"):
        return FakeResult([("postgres", "tradex_migrator", "PostgreSQL 17.12 on aarch64, server")])
    if text.startswith("SELECT c.relname") and "FROM pg_class c" in text:
        return FakeResult([(name,) for name in ALL_TABLE_NAMES + ("schema_migrations",)])
    match = re.fullmatch(r'SELECT count\(\*\) FROM public\."([a-z_]+)"', text)
    if match:
        return FakeResult([(0,)])
    if text == "SELECT version FROM public.schema_migrations ORDER BY version":
        return FakeResult([("000_baseline_core_schema.sql",), ("001_research_context_snapshots.sql",)])
    if text == "SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = %s::name)":
        return FakeResult([(True,)])
    if text == "SELECT has_table_privilege(%s::name, 'public.research_runs', 'SELECT')":
        role = params[0]
        return FakeResult([(role in {"tradex_app", "tradex_research", "tradex_ro"},)])
    if text in {
        "SELECT has_column_privilege(%s::name, 'public.research_runs', 'objective', 'INSERT')",
        "SELECT has_column_privilege(%s::name, 'public.research_runs', 'status', 'UPDATE')",
    }:
        role = params[0]
        return FakeResult([(role in {"tradex_app", "tradex_research"},)])
    if text == "SELECT has_table_privilege(%s::name, 'public.research_runs', 'DELETE')":
        return FakeResult([(False,)])
    raise AssertionError(f"Unexpected administrative SQL: {text}")


class VerifyConnectivityRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.verify = load_verifier()

    def run_verifier(self, argv, env, handler):
        connection = FakeConnection(handler)
        with (
            patch.dict(os.environ, env, clear=True),
            patch.object(self.verify.psycopg, "connect", return_value=connection) as connect_mock,
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            code = self.verify.main(argv)
        return code, output.getvalue(), connection, connect_mock

    def test_default_runtime_verification_succeeds_with_restricted_permissions(self):
        code, output, connection, connect_mock = self.run_verifier(
            [],
            {"DATABASE_URL": RUNTIME_URL, "TRADEX_ADMIN_DATABASE_URL": ADMIN_URL},
            runtime_handler,
        )
        self.assertEqual(code, 0)
        self.assertIn("Connected: database=postgres user=tradex_app", output)
        self.assertIn("Mode: runtime (connectivity and core tables only)", output)
        self.assertIn("present  public.research_runs rows=3", output)
        self.assertIn("present  public.research_context_snapshots rows=2", output)
        self.assertNotIn("schema_migrations", output)
        self.assertNotIn("Runtime role grants:", output)
        self.assertNotIn("runtime-secret-marker", output)

        kwargs = connect_mock.call_args.kwargs
        self.assertEqual(kwargs["user"], "tradex_app.wuoqplbcokhuxpexkajx")
        self.assertEqual(kwargs["port"], 6543)
        self.assertEqual(kwargs["sslmode"], "require")
        self.assertEqual(kwargs["connect_timeout"], 5)
        self.assertIsNone(kwargs["prepare_threshold"])
        self.assertEqual(kwargs["application_name"], "tradex-verify-runtime")

        self.assertEqual(normalized(connection.calls[0][0]), "SET TRANSACTION READ ONLY")
        for sql, params in connection.calls:
            text = normalized(sql)
            self.assertNotIn("schema_migrations", text)
            for inaccessible in INACCESSIBLE_TO_RUNTIME[1:]:
                self.assertNotIn(inaccessible, text)
            if params is not None:
                for value in params:
                    if isinstance(value, str):
                        self.assertNotIn(value, INACCESSIBLE_TO_RUNTIME)
            self.assertNotIn("pg_roles", text)
            self.assertNotIn("has_table_privilege", text)

        count_queries = [
            normalized(sql) for sql, _ in connection.calls
            if normalized(sql).startswith("SELECT count(*)")
        ]
        self.assertEqual(count_queries, [
            'SELECT count(*) FROM public."research_runs"',
            'SELECT count(*) FROM public."research_context_snapshots"',
        ])

    def test_runtime_verification_reports_missing_core_table_without_admin_queries(self):
        def handler(connection, sql, params):
            text = normalized(sql)
            if text == "SET TRANSACTION READ ONLY":
                return FakeResult()
            if text.startswith("SELECT current_database(), current_user, version()"):
                return FakeResult([("postgres", "tradex_app", "PostgreSQL 17.12 on aarch64, server")])
            if text.startswith("SELECT c.relname"):
                return FakeResult([("research_runs",)])
            if text == 'SELECT count(*) FROM public."research_runs"':
                return FakeResult([(0,)])
            raise AssertionError(f"Unexpected runtime SQL: {text}")

        code, output, connection, _ = self.run_verifier(
            [], {"DATABASE_URL": RUNTIME_URL}, handler
        )
        self.assertEqual(code, 1)
        self.assertIn("present  public.research_runs rows=0", output)
        self.assertIn("MISSING  public.research_context_snapshots", output)
        self.assertNotIn("schema_migrations", output)
        self.assertNotIn("Runtime role grants:", output)
        self.assertFalse(any("schema_migrations" in normalized(sql) for sql, _ in connection.calls))


class VerifyConnectivityAdminConfigTests(unittest.TestCase):
    def setUp(self):
        self.verify = load_verifier()

    def run_verifier(self, argv, env, handler=admin_handler):
        connection = FakeConnection(handler)
        with (
            patch.dict(os.environ, env, clear=True),
            patch.object(self.verify.psycopg, "connect", return_value=connection) as connect_mock,
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            code = self.verify.main(argv)
        return code, output.getvalue(), connection, connect_mock

    def test_admin_modes_refuse_without_explicit_admin_configuration(self):
        runtime_env = {"DATABASE_URL": RUNTIME_URL}
        for argv in (["--admin"], ["--all"], ["--grants"], ["--all", "--grants"]):
            with self.subTest(argv=argv):
                code, output, connection, connect_mock = self.run_verifier(argv, runtime_env)
                self.assertEqual(code, 2)
                self.assertIn("TRADEX_ADMIN_DATABASE_URL", output)
                self.assertNotIn("runtime-secret-marker", output)
                self.assertNotIn(RUNTIME_URL, output)
                self.assertEqual(connection.calls, [])
                connect_mock.assert_not_called()

    def test_admin_mode_refuses_blank_admin_configuration_even_with_runtime_url(self):
        env = {"DATABASE_URL": RUNTIME_URL, "TRADEX_ADMIN_DATABASE_URL": "   "}
        code, output, connection, connect_mock = self.run_verifier(["--admin"], env)
        self.assertEqual(code, 2)
        self.assertIn("TRADEX_ADMIN_DATABASE_URL", output)
        self.assertNotIn("runtime-secret-marker", output)
        self.assertEqual(connection.calls, [])
        connect_mock.assert_not_called()

    def test_invalid_admin_url_never_echoes_secret_and_never_falls_back(self):
        env = {
            "DATABASE_URL": RUNTIME_URL,
            "TRADEX_ADMIN_DATABASE_URL": "mysql://admin:admin-secret-marker@host/db",
        }
        code, output, connection, connect_mock = self.run_verifier(["--admin"], env)
        self.assertEqual(code, 2)
        self.assertIn("TRADEX_ADMIN_DATABASE_URL", output)
        self.assertNotIn("admin-secret-marker", output)
        self.assertNotIn(RUNTIME_URL, output)
        self.assertEqual(connection.calls, [])
        connect_mock.assert_not_called()

    def test_admin_mode_refuses_when_owner_membership_cannot_be_established(self):
        def make_handler(guard_result):
            def handler(connection, sql, params):
                text = normalized(sql)
                if text == "SET TRANSACTION READ ONLY":
                    return FakeResult()
                if text.startswith("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = %s::name), EXISTS ("):
                    return FakeResult([guard_result])
                raise AssertionError(f"Unexpected SQL after failed guard: {text}")
            return handler

        cases = (
            ("owner_role_missing", (False, False)),
            ("owner_role_exists_but_not_member", (True, False)),
        )
        for label, guard_result in cases:
            with self.subTest(label=label):
                code, output, connection, connect_mock = self.run_verifier(
                    ["--admin"],
                    {"DATABASE_URL": RUNTIME_URL, "TRADEX_ADMIN_DATABASE_URL": ADMIN_URL},
                    make_handler(guard_result),
                )
                self.assertEqual(code, 2)
                self.assertIn("Administrative verification refused:", output)
                self.assertIn("tradex_owner", output)
                self.assertNotIn("admin-secret-marker", output)
                self.assertNotIn("runtime-secret-marker", output)
                self.assertEqual(len(connection.calls), 2)
                self.assertEqual(normalized(connection.calls[0][0]), "SET TRANSACTION READ ONLY")
                self.assertIn("pg_has_role", connection.calls[1][0])
                connect_mock.assert_called_once()

    def test_admin_mode_verifies_all_tables_migrations_and_grants_with_admin_url(self):
        code, output, connection, connect_mock = self.run_verifier(
            ["--admin"],
            {"DATABASE_URL": RUNTIME_URL, "TRADEX_ADMIN_DATABASE_URL": ADMIN_URL},
            admin_handler,
        )
        self.assertEqual(code, 0)
        self.assertIn("Connected: database=postgres user=tradex_migrator", output)
        self.assertIn(
            "Mode: administrative (all seven tables, migration tracking, runtime role grants)",
            output,
        )
        for table in ALL_TABLE_NAMES:
            self.assertIn(f"present  public.{table} rows=0", output)
        self.assertIn("Migration tracking (schema_migrations): present", output)
        self.assertIn("applied  000_baseline_core_schema.sql", output)
        self.assertIn("applied  001_research_context_snapshots.sql", output)
        self.assertIn("Runtime role grants:", output)
        self.assertIn("tradex_app: select, insert, update on research_runs", output)
        self.assertIn("tradex_research: select, insert, update on research_runs", output)
        self.assertIn("tradex_marketdata: none on research_runs", output)
        self.assertIn("tradex_ro: select on research_runs", output)
        self.assertNotIn("admin-secret-marker", output)
        self.assertNotIn("runtime-secret-marker", output)
        self.assertNotIn(ADMIN_URL, output)
        self.assertNotIn(RUNTIME_URL, output)

        kwargs = connect_mock.call_args.kwargs
        self.assertEqual(kwargs["user"], "tradex_migrator.wuoqplbcokhuxpexkajx")
        self.assertEqual(kwargs["password"], "admin-secret-marker")
        self.assertEqual(kwargs["port"], 5432)
        self.assertEqual(kwargs["sslmode"], "require")
        self.assertEqual(kwargs["connect_timeout"], 5)
        self.assertIsNone(kwargs["prepare_threshold"])
        self.assertEqual(kwargs["application_name"], "tradex-verify-admin")

        sql_texts = [normalized(sql) for sql, _ in connection.calls]
        self.assertEqual(sql_texts[0], "SET TRANSACTION READ ONLY")
        self.assertTrue(any("pg_has_role" in text for text in sql_texts))
        self.assertIn("SELECT version FROM public.schema_migrations ORDER BY version", sql_texts)
        self.assertTrue(any("has_table_privilege" in text for text in sql_texts))
        self.assertTrue(any("has_column_privilege" in text for text in sql_texts))
        counted = {
            match.group(1)
            for text in sql_texts
            if (match := re.fullmatch(r'SELECT count\(\*\) FROM public\."([a-z_]+)"', text))
        }
        self.assertEqual(counted, set(ALL_TABLE_NAMES))
        for sql, params in connection.calls:
            text = normalized(sql)
            for forbidden in ("INSERT INTO", "UPDATE ", "DELETE FROM", "CREATE TABLE", "DROP ", "ALTER ", "TRUNCATE "):
                self.assertNotIn(forbidden, text.upper())

    def test_legacy_admin_aliases_use_admin_connection_and_full_checks(self):
        for argv in (["--all"], ["--grants"], ["--all", "--grants"]):
            with self.subTest(argv=argv):
                code, output, connection, connect_mock = self.run_verifier(
                    argv,
                    {"DATABASE_URL": RUNTIME_URL, "TRADEX_ADMIN_DATABASE_URL": ADMIN_URL},
                    admin_handler,
                )
                self.assertEqual(code, 0)
                self.assertIn("Connected: database=postgres user=tradex_migrator", output)
                self.assertIn("Migration tracking (schema_migrations): present", output)
                self.assertEqual(connect_mock.call_args.kwargs["user"], "tradex_migrator.wuoqplbcokhuxpexkajx")
                self.assertEqual(connect_mock.call_args.kwargs["password"], "admin-secret-marker")
                self.assertTrue(any("has_table_privilege" in normalized(sql) for sql, _ in connection.calls))


if __name__ == "__main__":
    unittest.main()
