from contextlib import nullcontext
from datetime import datetime, timezone
import os
import unittest
from unittest.mock import patch
from uuid import UUID, uuid4

import psycopg
from fastapi.testclient import TestClient

from app.application import create_app
from tests.postgres_support import isolated_connection
from app.repositories import research_repository as repo
from app.schemas.research import FindingsResponse
from app.services import research_service as service
from app.workflows.state_machine import InvalidTransition, RunStatus as S, validate_transition

PATH = "/api/v1/research-runs"
BODY = {"objective": "Investigate trend-following behavior",
        "universe": ["ASSET_A", "ASSET_B"], "timeframe": "1d"}


class LifecycleTests(unittest.TestCase):
    def test_research_path(self):
        path = [S.CREATED, S.COLLECTING, S.RESEARCHING, S.SYNTHESISING,
                S.BUILDING, S.VALIDATING, S.APPROVAL_PENDING, S.REVISE, S.COLLECTING]
        for source, target in zip(path, path[1:]):
            validate_transition(source, target)
            validate_transition(source, S.STOPPED)
            validate_transition(source, S.FAILED)
        validate_transition(S.VALIDATING, S.REJECTED)

    def test_reject_skips_terminal_restarts_and_activation(self):
        with self.assertRaises(InvalidTransition):
            validate_transition(S.CREATED, S.VALIDATING)
        for current in S:
            for target in S:
                if current in {S.FAILED, S.STOPPED, S.REJECTED} or target in {
                    S.LIVE_ACTIVE, S.PAPER_ACTIVE, current
                }:
                    with self.assertRaises(InvalidTransition):
                        validate_transition(current, target)


class ResearchApiTests(unittest.TestCase):
    def setUp(self):
        self.connect = self.enterContext(patch.object(repo, "get_connection"))
        conn = self.connect.return_value.__enter__.return_value
        self.cursor = conn.cursor.return_value.__enter__.return_value
        self.client = self.enterContext(TestClient(create_app()))

    def test_parameterized_create_and_fetch(self):
        body = {**BODY, "objective": "Compare O'Brien's signals"}
        run_id = uuid4()
        self.cursor.fetchone.return_value = dict(
            body, run_id=run_id, status="CREATED", context_version=1,
            started_at=datetime.now(timezone.utc),
        )
        response = self.client.post(PATH, json=body)
        self.assertEqual(response.status_code, 201)
        sql, params = self.cursor.execute.call_args.args
        self.assertNotIn(body["objective"], sql)
        self.assertEqual(params[0], body["objective"])
        self.assertEqual(params[1].obj, BODY["universe"])
        self.assertEqual(params[-1], "CREATED")
        fetched = self.client.get(f"{PATH}/{run_id}")
        self.assertEqual(fetched.status_code, 200)
        self.assertEqual(fetched.json(), response.json())
        self.assertEqual(self.cursor.execute.call_args.args[1], (run_id,))

    def test_validation_precedes_database_access(self):
        for invalid in ({"objective": " "}, {"objective": "a\x00b"}, {"universe": []},
                        {"universe": ["  "]}, {"universe": ["X", " X "]},
                        {"universe": [42]}, {"timeframe": "x" * 51}, {"timeframe": ""},
                        {"status": "LIVE_ACTIVE"}, {"run_id": str(uuid4())}):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.client.post(PATH, json={**BODY, **invalid}).status_code, 422)
        self.assertEqual(self.client.post(PATH, json={}).status_code, 422)
        self.assertEqual(self.client.get(PATH + "/wrong").status_code, 422)
        self.connect.assert_not_called()

    def test_missing_run_and_reserved_findings_contract(self):
        run_id = uuid4()
        self.cursor.fetchone.return_value = None
        self.assertEqual(self.client.get(f"{PATH}/{run_id}").status_code, 404)
        self.assertEqual(FindingsResponse(run_id=run_id, findings=[]).findings, [])
        self.assertEqual(self.client.get(f"{PATH}/{run_id}/findings").status_code, 404)
        self.assertEqual(self.connect.call_count, 1)

    def test_transition_prevents_stale_writes(self):
        run_id = uuid4()
        row = dict(BODY, run_id=run_id, status="REVISE", context_version=2,
                   started_at=datetime.now(timezone.utc))
        self.cursor.fetchone.side_effect = [row, None]
        with self.assertRaises(repo.ResearchConflict):
            service.transition_run(run_id, S.COLLECTING)
        sql, params = self.cursor.execute.call_args.args
        self.assertIn("WHERE run_id = %s AND status = %s AND context_version = %s", sql)
        self.assertEqual(params, ("COLLECTING", 1, run_id, "REVISE", 2))

    def test_sanitized_errors(self):
        for error, code in [(psycopg.OperationalError, 503), (psycopg.errors.UniqueViolation, 409),
                            (psycopg.ProgrammingError, 500)]:
            self.cursor.execute.side_effect = error("private-marker")
            with self.assertLogs("tradex") as logs:
                response = self.client.post(PATH, json=BODY)
            self.assertEqual(response.status_code, code)
            self.assertNotIn("private-marker", response.text + str(logs.output))


@unittest.skipUnless(os.getenv("TRADEX_TEST_POSTGRES") == "1", "PostgreSQL opt-in")
class PostgreSQLTests(unittest.TestCase):
    def test_round_trip_and_transition_rollback(self):
        with isolated_connection() as connection:
            with patch("psycopg.connect", side_effect=AssertionError("Unexpected new connection")):
                with patch.object(repo, "get_connection", side_effect=lambda: nullcontext(connection)):
                    with TestClient(create_app()) as client:
                        first = client.post(PATH, json=BODY)
                        self.assertEqual(first.status_code, 201)
                        data = first.json()
                        run_id = UUID(data["run_id"])
                        self.assertEqual(data["status"], "CREATED")
                        self.assertEqual(data["context_version"], 1)
                        self.assertEqual(data["universe"], BODY["universe"])
                        second = client.post(PATH, json=BODY)
                        self.assertNotEqual(second.json()["run_id"], str(run_id))
                        self.assertEqual(client.get(f"{PATH}/{run_id}").json(), data)
                        original = service.get_run(run_id)
                        with self.assertRaises(InvalidTransition):
                            service.transition_run(run_id, S.LIVE_ACTIVE)
                        service.transition_run(run_id, S.COLLECTING)
                        with self.assertRaises(repo.ResearchConflict):
                            repo.transition(original, S.STOPPED)
                        from tests.test_research_snapshot_postgres import prepare_sample
                        prepare_sample(connection, run_id)
                        for target in (S.SYNTHESISING, S.REVISE, S.COLLECTING):
                            service.transition_run(run_id, target)
                        self.assertEqual(service.get_run(run_id).context_version, 2)
        with isolated_connection(read_only=True) as verifier:
            self.assertIsNot(verifier, connection)
            remaining = verifier.execute(
                "SELECT count(*) FROM public.research_runs WHERE run_id IN (%s, %s)",
                (run_id, UUID(second.json()["run_id"])),
            ).fetchone()
            self.assertEqual(remaining, (0,))
