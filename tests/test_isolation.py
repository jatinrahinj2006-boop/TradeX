import os
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

import psycopg

from tests.postgres_support import DATABASE, ROLE, IsolationError, isolated_connection


class IsolationTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            "TRADEX_TEST_POSTGRES": "1", "TEST_DB_NAME": DATABASE,
            "TEST_DB_HOST": "test.invalid", "TEST_DB_PORT": "5432",
            "TEST_DB_USER": ROLE, "TEST_DB_PASSWORD": uuid4().hex,
            "DB_NAME": "backend_db", "DB_PASSWORD": uuid4().hex,
        }, clear=True))
        self.connect = self.enterContext(patch("psycopg.connect"))
        self.db = self.connect.return_value.__enter__.return_value
        self.db.execute.return_value.fetchone.return_value = (DATABASE, ROLE, ROLE)

    def test_no_fallback(self):
        for key in ("HOST", "PORT", "NAME", "USER", "PASSWORD"):
            with self.subTest(key=key), patch.dict(os.environ):
                del os.environ["TEST_DB_" + key]
                with self.assertRaises(IsolationError), isolated_connection():
                    self.fail("Unexpected connection")
        self.connect.assert_not_called()

    def test_reject_unsafe_settings(self):
        for key, value in [
            ("TRADEX_TEST_POSTGRES", "0"), ("TEST_DB_NAME", "backend_db"),
            ("TEST_DB_NAME", "tradex_test "), ("TEST_DB_PORT", "65536"),
            ("TEST_DB_USER", "other"), ("DB_USER", ROLE),
            ("TEST_DB_PASSWORD", os.environ["DB_PASSWORD"]),
        ]:
            with patch.dict(os.environ, {key: value}):
                with self.assertRaises(IsolationError), isolated_connection():
                    self.fail("Unexpected connection")
        self.connect.assert_not_called()

    def test_mismatch_never_yields(self):
        for identity in [("backend_db", ROLE, ROLE), (DATABASE, ROLE, "other"),
                         (DATABASE, "other", ROLE), None]:
            self.db.execute.return_value.fetchone.return_value = identity
            with self.assertRaises(IsolationError), isolated_connection():
                self.fail("Unverified connection reached caller")
        self.assertEqual(self.db.execute.call_count, 4)
        for statement in self.db.execute.call_args_list:
            self.assertTrue(statement.args[0].startswith("SELECT pg_catalog.current_database()"))

    def test_independent_sessions_and_forced_rollback(self):
        first, second = MagicMock(), MagicMock()
        self.connect.side_effect = [first, second]
        for session in (first, second):
            db = session.__enter__.return_value
            db.execute.return_value.fetchone.return_value = (DATABASE, ROLE, ROLE)
        with isolated_connection() as writer:
            self.assertFalse(writer.read_only)
        first.__exit__.assert_called_once()
        with isolated_connection(read_only=True) as verifier:
            self.assertIsNot(writer, verifier)
            self.assertTrue(verifier.read_only)
        for db in (writer, verifier):
            db.transaction.assert_called_once_with(force_rollback=True)
            db.transaction.return_value.__exit__.assert_called_once()
        for call in self.connect.call_args_list:
            self.assertEqual(call.kwargs["dbname"], DATABASE)
            self.assertEqual(call.kwargs["user"], ROLE)

    def test_driver_failure_is_sanitized(self):
        marker = uuid4().hex
        self.connect.side_effect = psycopg.OperationalError(marker)
        with self.assertRaises(IsolationError) as caught, isolated_connection():
            self.fail("Unexpected connection")
        self.assertNotIn(marker, str(caught.exception))
