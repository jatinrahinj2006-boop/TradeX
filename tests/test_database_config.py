"""Offline tests for DATABASE_URL support, precedence, TLS defaults and health checks."""
import os
import unittest
from unittest.mock import patch

import psycopg
from fastapi.testclient import TestClient

from app.application import create_app
from app.core.config import (
    ConfigurationError,
    get_admin_database_config,
    get_database_config,
)

LOCAL_DB = {
    "DB_HOST": "localhost", "DB_PORT": "5432", "DB_NAME": "backend_db",
    "DB_USER": "postgres", "DB_PASSWORD": "local-marker",
    "LIVE_TRADING_ENABLED": "false", "TRADING_MODE": "PAPER",
}


class DatabaseConfigTests(unittest.TestCase):
    def test_db_star_fallback_preserved_for_local(self):
        with patch.dict(os.environ, LOCAL_DB, clear=True):
            config = get_database_config()
        self.assertEqual(config, {
            "host": "localhost", "port": 5432, "dbname": "backend_db",
            "user": "postgres", "password": "local-marker",
        })

    def test_db_star_remote_host_requires_tls_by_default(self):
        with patch.dict(os.environ, {**LOCAL_DB, "DB_HOST": "db.example.supabase.co"}, clear=True):
            self.assertEqual(get_database_config()["sslmode"], "require")

    def test_database_url_takes_precedence_and_decodes_credentials(self):
        url = ("postgresql://tradex_app.abcdefghij:p%40ss%3Aword%2F1@"
               "aws-0-ap-south-1.pooler.supabase.com:6543/postgres?sslmode=require")
        with patch.dict(os.environ, {**LOCAL_DB, "DATABASE_URL": url}, clear=True):
            config = get_database_config()
        self.assertEqual(config, {
            "host": "aws-0-ap-south-1.pooler.supabase.com", "port": 6543,
            "dbname": "postgres", "user": "tradex_app.abcdefghij",
            "password": "p@ss:word/1", "sslmode": "require",
        })

    def test_database_url_postgres_scheme_and_default_port(self):
        url = "postgres://app:secret@db.example.com/appdb"
        with patch.dict(os.environ, {"DATABASE_URL": url}, clear=True):
            config = get_database_config()
        self.assertEqual(config["port"], 5432)
        self.assertEqual(config["sslmode"], "require")

    def test_local_url_keeps_driver_default_tls_unless_requested(self):
        with patch.dict(os.environ, {"DATABASE_URL": "postgresql://u:p@localhost:5432/x"}, clear=True):
            self.assertNotIn("sslmode", get_database_config())
        with patch.dict(os.environ, {"DATABASE_URL": "postgresql://u:p@localhost:5432/x?sslmode=disable"}, clear=True):
            self.assertEqual(get_database_config()["sslmode"], "disable")

    def test_blank_database_url_falls_back_to_db_star(self):
        with patch.dict(os.environ, {**LOCAL_DB, "DATABASE_URL": "   "}, clear=True):
            self.assertEqual(get_database_config()["dbname"], "backend_db")

    def test_invalid_database_urls_never_echo_values(self):
        marker = "very-private-marker"
        invalid_urls = [
            f"mysql://u:{marker}@host/db",
            f"postgresql://u@host/db",
            f"postgresql://u:{marker}@/db",
            f"postgresql://u:{marker}@host/",
            f"postgresql://u:{marker}@host:70000/db",
            f"postgresql://u:{marker}@host:abc/db",
            f"postgresql://u:{marker}@host/db?sslmode=invalid",
            f"postgresql://u:{marker}@host/db?channel_binding=invalid",
            f"postgresql://u:{marker}@host/db?service=other",
            f"postgresql://u:{marker}@host/db?sslrootcert=",
            f"postgresql://u:{marker}@host/db?host=/tmp",
            "not a url",
        ]
        for url in invalid_urls:
            with self.subTest(url=url.split("@")[1] if "@" in url else "bare"):
                with patch.dict(os.environ, {"DATABASE_URL": url}, clear=True):
                    with self.assertRaises(ConfigurationError) as caught:
                        get_database_config()
                self.assertNotIn(marker, str(caught.exception))

    def test_connection_centralises_timeout_and_transaction_pooler_safety(self):
        url = "postgresql://tradex_app.ref:pw@aws-0-ap-south-1.pooler.supabase.com:6543/postgres"
        with patch.dict(os.environ, {"DATABASE_URL": url}, clear=True):
            with patch("app.db.connection.psycopg.connect") as connect:
                from app.db.connection import get_connection
                get_connection()
        kwargs = connect.call_args.kwargs
        self.assertEqual(kwargs["host"], "aws-0-ap-south-1.pooler.supabase.com")
        self.assertEqual(kwargs["port"], 6543)
        self.assertEqual(kwargs["sslmode"], "require")
        self.assertEqual(kwargs["connect_timeout"], 5)
        self.assertIsNone(kwargs["prepare_threshold"])
        self.assertEqual(kwargs["application_name"], "tradex-backend")

    def test_db_check_handles_bad_url_and_driver_failure_gracefully(self):
        with patch.dict(os.environ, {"DATABASE_URL": "postgresql://u:private-marker@host:99999/db",
                                      "LIVE_TRADING_ENABLED": "false", "TRADING_MODE": "PAPER"}, clear=True):
            with TestClient(create_app()) as client, self.assertLogs("tradex") as logs:
                response = client.get("/db-check")
                self.assertEqual(response.status_code, 503)
                self.assertNotIn("private-marker", response.text + str(logs.output))
                self.assertEqual(client.get("/health").status_code, 200)

        with patch.dict(os.environ, LOCAL_DB, clear=True):
            with patch("app.db.connection.psycopg.connect",
                       side_effect=psycopg.OperationalError("private-marker")):
                with TestClient(create_app()) as client, self.assertLogs("tradex") as logs:
                    response = client.get("/db-check")
                    self.assertEqual(response.status_code, 503)
                    self.assertNotIn("private-marker", response.text + str(logs.output))
                    self.assertEqual(response.json(),
                                     {"detail": "Database connection failed. Check your database settings."})


class AdminDatabaseConfigTests(unittest.TestCase):
    def test_admin_config_requires_explicit_url_and_never_falls_back(self):
        runtime_url = "postgresql://tradex_app.ref:runtime-marker@pooler.example:6543/postgres"
        with patch.dict(os.environ, {**LOCAL_DB, "DATABASE_URL": runtime_url}, clear=True):
            with self.assertRaises(ConfigurationError) as caught:
                get_admin_database_config()
        self.assertIn("TRADEX_ADMIN_DATABASE_URL", str(caught.exception))
        self.assertNotIn("runtime-marker", str(caught.exception))

        with patch.dict(os.environ, {**LOCAL_DB, "TRADEX_ADMIN_DATABASE_URL": "   "}, clear=True):
            with self.assertRaises(ConfigurationError) as caught:
                get_admin_database_config()
        self.assertIn("TRADEX_ADMIN_DATABASE_URL", str(caught.exception))

    def test_admin_config_parses_only_admin_url_and_keeps_runtime_separate(self):
        admin_url = (
            "postgresql://tradex_migrator.ref:admin%40marker@"
            "aws-1-eu-west-1.pooler.supabase.com:5432/postgres"
        )
        runtime_url = (
            "postgresql://tradex_app.ref:runtime-marker@"
            "aws-1-eu-west-1.pooler.supabase.com:6543/postgres"
        )
        with patch.dict(os.environ, {
            "DATABASE_URL": runtime_url,
            "TRADEX_ADMIN_DATABASE_URL": admin_url,
        }, clear=True):
            admin_config = get_admin_database_config()
            runtime_config = get_database_config()
        self.assertEqual(admin_config, {
            "host": "aws-1-eu-west-1.pooler.supabase.com", "port": 5432,
            "dbname": "postgres", "user": "tradex_migrator.ref",
            "password": "admin@marker", "sslmode": "require",
        })
        self.assertEqual(runtime_config["user"], "tradex_app.ref")
        self.assertEqual(runtime_config["port"], 6543)

    def test_invalid_admin_url_never_echoes_secret_and_names_admin_setting(self):
        marker = "admin-private-marker"
        for url in (
            f"mysql://u:{marker}@host/db",
            f"postgresql://u:{marker}@host:70000/db",
            f"postgresql://u:{marker}@host/db?sslmode=invalid",
        ):
            with self.subTest(url=url.split("@")[1] if "@" in url else "bare"):
                with patch.dict(os.environ, {"TRADEX_ADMIN_DATABASE_URL": url}, clear=True):
                    with self.assertRaises(ConfigurationError) as caught:
                        get_admin_database_config()
                self.assertIn("TRADEX_ADMIN_DATABASE_URL", str(caught.exception))
                self.assertNotIn(marker, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
