import importlib
import os
import unittest
from unittest.mock import patch

import psycopg
from fastapi.testclient import TestClient

from app.application import create_app
from app.core.config import ConfigurationError, get_database_config


class FoundationTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {
            "DB_HOST": "localhost", "DB_PORT": "5432", "DB_NAME": "example",
            "DB_USER": "test", "DB_PASSWORD": "mock-secret",
            "LIVE_TRADING_ENABLED": "false", "TRADING_MODE": "PAPER",
        }, clear=True))
        self.connect = self.enterContext(patch("app.db.connection.psycopg.connect"))
        self.client = self.enterContext(TestClient(create_app()))

    def test_home_and_health_do_not_connect(self):
        self.assertEqual(self.client.get("/").json(), {"message": "Welcome to my backend project!"})
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "healthy"})
        self.connect.assert_not_called()

    def test_database_success_and_cleanup(self):
        connection = self.connect.return_value
        cursor = connection.__enter__.return_value.cursor.return_value
        query = cursor.__enter__.return_value
        query.fetchone.return_value = ("example",)
        response = self.client.get("/db-check")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "connected", "database": "example"})
        query.execute.assert_called_once_with("SELECT current_database();")
        cursor.__exit__.assert_called_once()
        connection.__exit__.assert_called_once()

    def test_sanitized_errors(self):
        for error, status in [(psycopg.OperationalError, 503), (RuntimeError, 500)]:
            with self.subTest(status=status), self.assertLogs("tradex") as logs:
                self.connect.side_effect = error("mock-secret")
                response = self.client.get("/db-check")
                self.assertEqual(response.status_code, status)
                self.assertIn("detail", response.json())
                self.assertNotIn("mock-secret", response.text + str(logs.output))

    def test_missing_configuration(self):
        del os.environ["DB_PASSWORD"]
        self.assertEqual(self.client.get("/db-check").status_code, 503)
        self.assertEqual(self.client.get("/health").status_code, 200)
        self.connect.assert_not_called()

    def test_port_validation(self):
        self.assertEqual(get_database_config()["port"], 5432)
        for port in ("", " ", "-1", "0", "65536", "abc"):
            os.environ["DB_PORT"] = port
            with self.assertRaises(ConfigurationError):
                get_database_config()

    def test_live_requests_denied(self):
        self.assertEqual(self.client.post("/api/v1/trading/live/activate").status_code, 403)
        self.connect.assert_not_called()

    def test_live_configuration_denied(self):
        for settings in ({"LIVE_TRADING_ENABLED": "true"}, {"TRADING_MODE": "LIVE"}):
            with patch.dict(os.environ, settings), self.assertRaises(ConfigurationError):
                create_app()

    def test_manual_check_import_is_inert(self):
        with patch("getpass.getpass", side_effect=AssertionError("Unexpected password prompt")):
            importlib.reload(importlib.import_module("db_test"))
        self.connect.assert_not_called()
