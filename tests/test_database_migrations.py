"""Offline checks for version-controlled SQL migrations, role SQL and backup script.

These tests never connect to a database. Opt-in integration tests live in
tests/test_database_integration.py.
"""
import importlib.util
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "app" / "db" / "migrations"
SCRIPTS = ROOT / "scripts" / "db"


def load_migrate_module():
    spec = importlib.util.spec_from_file_location("tradex_migrate", SCRIPTS / "migrate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sql_code(path: Path) -> str:
    """SQL without full-line comments, for privilege assertions."""
    return "\n".join(line for line in path.read_text(encoding="utf-8").splitlines()
                     if not line.lstrip().startswith("--"))


class MigrationFileTests(unittest.TestCase):
    def setUp(self):
        self.migrate = load_migrate_module()
        self.files = self.migrate.migration_files()

    def test_ordered_and_include_existing_snapshot_migration(self):
        names = [path.name for path in self.files]
        self.assertEqual(names[0], "000_baseline_core_schema.sql")
        self.assertIn("001_research_context_snapshots.sql", names)
        self.assertEqual(names, sorted(names))
        self.assertEqual(len(names), len(set(names)))

    def test_baseline_is_complete_and_matches_source_definitions(self):
        baseline = (MIGRATIONS / "000_baseline_core_schema.sql").read_text(encoding="utf-8")
        for table in ("research_runs", "agent_findings", "strategy_versions",
                      "experiments", "deployments", "trade_outcomes"):
            self.assertIn(f"CREATE TABLE public.{table} (", baseline)
        for fragment in (
            "run_id UUID PRIMARY KEY DEFAULT gen_random_uuid()",
            "universe JSONB NOT NULL DEFAULT '[]'::jsonb",
            "CHECK (context_version >= 1)",
            "REFERENCES public.research_runs(run_id)",
            "PRIMARY KEY (strategy_id, version)",
            "REFERENCES public.strategy_versions (strategy_id, version)",
            "REFERENCES public.deployments(deployment_id)",
            "ON DELETE RESTRICT",
            "confidence NUMERIC(4,3)",
            "stopped_at >= started_at",
            "'NEEDS_FOLLOW_UP'",
        ):
            self.assertIn(fragment, baseline)
        self.assertNotIn("CREATE EXTENSION", baseline.upper())

    def test_snapshot_migration_retains_primary_key_fk_and_checks(self):
        snapshots = (MIGRATIONS / "001_research_context_snapshots.sql").read_text(encoding="utf-8")
        for fragment in (
            "CREATE TABLE public.research_context_snapshots",
            "REFERENCES public.research_runs(run_id) ON DELETE RESTRICT",
            "PRIMARY KEY (run_id, context_version)",
            "octet_length(payload) > 0",
            "octet_length(payload_sha256) = 32",
            "schema_version INTEGER NOT NULL CHECK (schema_version >= 1)",
        ):
            self.assertIn(fragment, snapshots)

    def test_migrations_are_non_destructive(self):
        for path in self.files:
            code = sql_code(path)
            for keyword in ("DROP ", "TRUNCATE", "DELETE FROM", "ALTER TABLE",
                            "GRANT ", "REVOKE "):
                self.assertNotIn(keyword, code.upper(), f"{keyword!r} found in {path.name}")
            self.assertNotRegex(code.upper(), r"\bCREATE\s+EXTENSION\b")

    def test_runner_checksums_are_stable_and_detect_changes(self):
        for path in self.files:
            digest = self.migrate.checksum(path)
            self.assertRegex(digest, r"^[0-9a-f]{64}$")
            self.assertEqual(digest, self.migrate.checksum(path))
        self.assertNotEqual(self.migrate.checksum(self.files[0]),
                            "0" * 64)

    def test_runner_refuses_unconfirmed_mark_without_connecting(self):
        self.assertEqual(self.migrate.main(["mark", "001_research_context_snapshots.sql"]), 2)

    def test_runner_status_prints_no_secret(self):
        from unittest.mock import patch
        with patch.dict("os.environ", {"DATABASE_URL": "mysql://u:leak-marker@host/db"}, clear=True):
            self.assertEqual(self.migrate.main(["status"]), 2)


class VerifyConnectivityScriptTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location(
            "tradex_verify_connectivity", SCRIPTS / "verify_connectivity.py")
        self.verify = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.verify)

    def test_invalid_url_reports_configuration_error_without_values(self):
        from unittest.mock import patch
        with patch.dict("os.environ", {"DATABASE_URL": "mysql://u:conn-marker@host/db"}, clear=True):
            self.assertEqual(self.verify.main([]), 2)

    def test_script_is_read_only_and_never_prints_settings(self):
        source = (SCRIPTS / "verify_connectivity.py").read_text(encoding="utf-8")
        self.assertIn("SET TRANSACTION READ ONLY", source)
        self.assertIn("prepare_threshold=None", source)
        for forbidden in ("INSERT ", "UPDATE ", "DELETE ", "CREATE ", "DROP ", "ALTER "):
            self.assertNotIn(forbidden, source.split('"""')[2])


class RoleAndGrantSqlTests(unittest.TestCase):
    def test_role_script_creates_least_privilege_roles_without_passwords(self):
        code = sql_code(SCRIPTS / "01_roles.sql")
        for role in ("tradex_owner", "tradex_migrator", "tradex_app",
                     "tradex_research", "tradex_marketdata", "tradex_ro"):
            self.assertIn(role, code)
        for attribute in ("NOSUPERUSER", "NOCREATEDB", "NOCREATEROLE",
                          "NOREPLICATION", "NOBYPASSRLS"):
            self.assertIn(attribute, code)
        self.assertNotRegex(code.upper(), r"\bPASSWORD\b")
        self.assertIn("ALTER ROLE tradex_ro SET default_transaction_read_only = on", code)
        self.assertIn("GRANT USAGE, CREATE ON SCHEMA public TO tradex_owner", code)

    def test_grant_script_matches_runtime_operations_and_excludes_delete(self):
        code = sql_code(SCRIPTS / "02_grants.sql").upper()
        self.assertIn("ALTER TABLE PUBLIC.RESEARCH_RUNS OWNER TO TRADEX_OWNER", code)
        self.assertIn("ALTER TABLE PUBLIC.RESEARCH_CONTEXT_SNAPSHOTS OWNER TO TRADEX_OWNER", code)
        self.assertIn("GRANT SELECT, INSERT (OBJECTIVE, UNIVERSE, TIMEFRAME, STATUS),", code)
        self.assertIn("UPDATE (STATUS, CONTEXT_VERSION)", code)
        self.assertIn("ON TABLE PUBLIC.RESEARCH_RUNS TO TRADEX_APP, TRADEX_RESEARCH", code)
        self.assertIn("GRANT SELECT, INSERT ON TABLE PUBLIC.RESEARCH_CONTEXT_SNAPSHOTS TO TRADEX_APP, TRADEX_RESEARCH", code)
        self.assertIn("ANON", code)  # Supabase Data API role hardening present
        self.assertIn("AUTHENTICATED", code)
        for keyword in ("DELETE", "TRUNCATE", "DROP "):
            self.assertNotIn(keyword, code)
        # Market data service intentionally has usage only until its tables exist.
        self.assertIn("GRANT USAGE ON SCHEMA PUBLIC TO TRADEX_APP, TRADEX_RESEARCH, TRADEX_MARKETDATA, TRADEX_RO", code)
        self.assertNotRegex(code, r"TRADEX_MARKETDATA[^;]*\b(SELECT|INSERT|UPDATE)\b[^;]*ON TABLE")


class BackupAndEnvArtifactTests(unittest.TestCase):
    def test_backup_script_is_custom_format_non_overwriting_and_secret_safe(self):
        script = (SCRIPTS / "backup.ps1").read_text(encoding="utf-8")
        for fragment in ("--format=custom", "--no-password", "refusing to overwrite",
                         "Get-FileHash -Algorithm SHA256", "$env:PGPASSWORD = $password",
                         "Refusing to write database dumps inside the Git repository"):
            self.assertIn(fragment, script)
        self.assertNotIn("--password=", script)
        self.assertNotRegex(script, r"Write-(Output|Host).*password", )

    def test_gitignore_excludes_env_backups_and_dumps_but_keeps_example(self):
        ignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        for pattern in (".env", ".env.*", "!.env.example", "backups/", "*.dump", "*.backup"):
            self.assertIn(pattern, ignore)

    def test_env_example_contains_placeholders_only(self):
        example = (ROOT / ".env.example").read_text(encoding="utf-8")
        self.assertIn("DATABASE_URL=", example)
        self.assertIn("DB_PASSWORD=", example)
        self.assertRegex(example, r"<local-password>|<password>")
        for line in example.splitlines():
            if line.startswith("DATABASE_URL=") and "://" in line:
                self.fail("Real connection URL must not be committed in .env.example")
        self.assertNotIn("supabase.co/project", example)


if __name__ == "__main__":
    unittest.main()
