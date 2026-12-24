"""Offline snapshot round trips, corruption checks and transaction boundaries."""
from copy import deepcopy
from dataclasses import replace
from datetime import UTC
from decimal import Decimal
import json
import unittest
from unittest.mock import patch

import psycopg

from app.db.connection import DatabaseUnavailable
from app.repositories import research_repository as runs, research_snapshot_repository as repo
from app.schemas.research import ResearchRun
from app.schemas.research_data import ResearchDataContext
from app.schemas.research_snapshot import (
    ResearchSnapshotInvalid, ResearchSnapshotNotFound, UnsupportedSnapshotVersion,
    build_research_snapshot, deserialize_snapshot, serialize_snapshot, snapshot_digest,
)
from app.services.research_data_service import prepare_research_data, recover_research_data
from app.services.research_service import RunNotFound
from app.workflows.state_machine import InvalidTransition, RunStatus as S
from tests.test_data_contracts import BAR, END, LATER, MACRO, PORTFOLIO, SOURCE
from tests.test_quality_service import SLOT, batches, evaluate, scope

OBJECTIVE = "Research \u0394"


def sample():
    bar = BAR | dict(close_price="11.1234567890123456789000")
    old = MACRO | dict(revision_number=1)
    result = evaluate(
        scope(indicators=["SAMPLE_RATE", "OPT"], policy={"optional_indicators": ["OPT"]}),
        market_records=[bar, bar, dict(available_at=LATER)], expected_bars=[SLOT],
        news_records=[dict(available_at="2025-01-01T01:00:00Z")],
        macro_records=[old, old, MACRO],
        portfolio_records=[PORTFOLIO, PORTFOLIO | dict(as_of=END, source_reference="second")],
    )
    context = ResearchDataContext(run_id=SOURCE, context_version=1, objective=OBJECTIVE,
                                  bundle=result.bundle)
    return build_research_snapshot(context, result)


def encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


class CodecTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = sample()
        self.raw = serialize_snapshot(self.snapshot)
        self.data = json.loads(self.raw)

    def reject(self, raw):
        with self.assertRaises(ResearchSnapshotInvalid):
            deserialize_snapshot(raw, snapshot_digest(raw))

    def change(self, path, value):
        data = deepcopy(self.data)
        parts = path.split(".")
        node = data
        for key in parts[:-1]:
            node = node[int(key)] if key.isdigit() else node[key]
        node[parts[-1]] = value
        self.reject(encode(data))

    def overlapping_snapshot(self, **kwargs):
        later = BAR | dict(revision_number=2, bar_open_at="2025-03-01T09:30:00Z")
        quality = evaluate(market_records=[BAR, later], **kwargs)
        context = ResearchDataContext(run_id=SOURCE, context_version=1, objective=OBJECTIVE,
                                      bundle=quality.bundle)
        return build_research_snapshot(context, quality)

    def test_overlapping_claimed_market_coverage_rejected(self):
        data = json.loads(serialize_snapshot(self.overlapping_snapshot()))
        market = data["market"]["diagnostics"][0]
        self.assertEqual(len(market["observed"]), 2)
        market.update(expected=2, covered=2)
        raw = encode(data)
        with self.assertRaises(ResearchSnapshotInvalid):
            deserialize_snapshot(raw, snapshot_digest(raw))

    def test_presence_only_overlapping_observations_preserved(self):
        # With a schedule the extra observation is unexpected, not a second due slot.
        for kwargs in ({}, {"expected_bars": [SLOT]}):
            with self.subTest(kwargs=kwargs):
                snapshot = self.overlapping_snapshot(**kwargs)
                raw = serialize_snapshot(snapshot)
                recovered = deserialize_snapshot(raw, snapshot_digest(raw))
                self.assertEqual(recovered, snapshot)
                self.assertEqual(len(recovered.context.bundle.market), 2)

    def test_portfolio_diagnostic_decimal_scale_mismatch(self):
        for field in ("nav_from_reported", "nav_from_calculated", "calculated_values"):
            with self.subTest(field=field):
                data = deepcopy(self.data)
                check = data["portfolio"]["diagnostics"][0]
                if field == "calculated_values":
                    check[field][0] += "0"
                else:
                    check[field] += "0"
                self.reject(encode(data))

    def test_canonical_typed_round_trip(self):
        self.assertEqual(self.raw, serialize_snapshot(sample()))
        self.assertEqual(self.raw, encode(self.data))
        self.assertNotIn(b'"research_ready"', self.raw)
        self.assertNotIn(b'"severity"', self.raw)
        restored = deserialize_snapshot(self.raw, snapshot_digest(self.raw))
        self.assertEqual(restored, self.snapshot)
        self.assertEqual(restored.quality, self.snapshot.quality)
        self.assertIs(restored.quality.bundle, restored.context.bundle)
        self.assertEqual(restored.quality.report.status, "WARNING")
        self.assertEqual(restored.context.bundle.news, ())
        self.assertEqual(len(restored.portfolio.diagnostics), 2)
        self.assertEqual(restored.quality.report.totals.duplicates, 2)
        self.assertEqual(restored.quality.report.totals.superseded_revisions, 1)
        self.assertEqual(restored.context.bundle.macro[0].revision_number, 2)
        self.assertEqual(len(restored.macro.resolution.exclusions), 2)
        self.assertEqual(restored.market.resolution.availability_report.counts.future_excluded, 1)
        self.assertEqual(restored.news.report.counts.before_window_excluded, 1)

    def test_provenance_scale_and_window(self):
        context = deserialize_snapshot(self.raw, snapshot_digest(self.raw)).context
        bar = context.bundle.market[0]
        self.assertEqual((context.run_id, bar.source_id, bar.source_reference),
                         (SOURCE, SOURCE, BAR["source_reference"]))
        self.assertIs(bar.available_at.tzinfo, UTC)
        self.assertEqual(context.bundle.request.window, scope().window)
        value = "11.1234567890123456789000"
        self.assertEqual(bar.close_price.as_tuple(), Decimal(value).as_tuple())
        self.assertEqual(self.data["context"]["bundle"]["market"][0]["close_price"], value)

    def test_checksum_before_decode(self):
        with self.assertRaisesRegex(ResearchSnapshotInvalid, "checksum"):
            deserialize_snapshot(b"\xff", snapshot_digest(self.raw))
        with self.assertRaises(ResearchSnapshotInvalid):
            deserialize_snapshot(self.raw, bytes(32))

    def test_invalid_encoding_json_and_numbers(self):
        for raw in (b"\xff", b"{", b"[]", b'{"x":NaN}', b'{"x":Infinity}', self.raw+b" "):
            self.reject(raw)
        for value in (1.25, "NaN", "Infinity"):
            self.change("context.bundle.market.0.close_price", value)

    def test_missing_and_extra_fields(self):
        del self.data["market"]["resolution"]["availability_report"]
        self.reject(encode(self.data))
        self.change("portfolio.unknown", True)
        self.change("context.bundle.quality_report.research_ready", True)

    def test_version(self):
        self.data["schema_version"] = 2
        raw = encode(self.data)
        with self.assertRaises(UnsupportedSnapshotVersion):
            deserialize_snapshot(raw, snapshot_digest(raw))
        with self.assertRaises(UnsupportedSnapshotVersion):
            deserialize_snapshot(self.raw, snapshot_digest(self.raw), schema_version=2)

    def test_rechecks_semantics_after_digest_replacement(self):
        for path, value in [
            ("context.bundle.market.0.available_at", LATER),
            ("context.bundle.market.0.source_id", "00000000-0000-0000-0000-000000000011"),
            ("context.bundle.quality_report.categories.0.counts.accepted", 999),
            ("context.bundle.quality_report.categories.0.issues.0.code", "INVALID_RECORD"),
            ("market.resolution.records.0.close_price", "10.75"),
            ("market.resolution.availability_report.issues", []),
            ("market.resolution.exclusions.0.counter", "conflicts"),
            ("market.diagnostics.0.covered", 0),
            ("news.diagnostics.events", 4),
            ("macro.diagnostics.present", []),
            ("macro.resolution.exclusions.1.record.available_at", LATER),
            ("macro.resolution.exclusions.1.record.unit", "changed"),
            ("macro.resolution.exclusions", []),
            ("portfolio.diagnostics.0.nav_from_reported", "999"),
            ("portfolio.diagnostics.0.snapshot.source_reference", "changed"),
            ("portfolio.diagnostics", []),
        ]:
            with self.subTest(path=path):
                self.change(path, value)

    def test_unrelated_quality_rejected(self):
        with self.assertRaises(ResearchSnapshotInvalid):
            build_research_snapshot(self.snapshot.context, evaluate())


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        self.run = ResearchRun(run_id=SOURCE, status=S.COLLECTING, objective=OBJECTIVE,
                               universe=["ASSET_A"], timeframe="1h", context_version=1, started_at=LATER)
        self.snapshot = sample()
        raw = serialize_snapshot(self.snapshot)
        self.row = dict(self.run) | dict(status=S.RESEARCHING, schema_version=1, payload=raw,
                                        payload_sha256=snapshot_digest(raw), created_at=self.run.started_at)
        self.open = self.enterContext(patch.object(repo, "get_connection"))
        self.conn = self.open.return_value.__enter__.return_value
        self.cursor = self.conn.cursor.return_value.__enter__.return_value
        self.cursor.fetchone.return_value = self.row
        self.conn.execute.return_value.rowcount = 1
        self.enterContext(patch("psycopg.connect", side_effect=AssertionError("Unexpected connection")))

    def recover(self):
        return recover_research_data(SOURCE, expected_context_version=1)

    def test_prepare_then_recover_from_inserted_bytes(self):
        with patch.object(runs, "get", return_value=self.run):
            prepared = prepare_research_data(SOURCE, scope(), expected_context_version=1, **batches())
        key, version, schema, raw, checksum = self.conn.execute.call_args.args[1]
        self.row.update(run_id=key, context_version=version, schema_version=schema,
                        payload=raw, payload_sha256=checksum)
        restored = self.recover()
        self.assertEqual(restored, prepared)
        self.assertIsNot(restored.context, prepared.context)
        self.assertEqual(restored.quality.news.diagnostics.events, 1)
        self.assertEqual(restored.quality.report.status, "PASS")

    def test_quality_failure_never_opens_snapshot_connection(self):
        inputs = batches()
        inputs["news_records"] = [{}]
        with patch.object(runs, "get", return_value=self.run):
            result = prepare_research_data(SOURCE, scope(), expected_context_version=1, **inputs)
        self.assertIsNone(result.context)
        self.assertEqual(result.quality.report.status, "FAIL")
        self.open.assert_not_called()

    def assert_rejected_before_connection(self, snapshot):
        with patch.object(runs, "transition", wraps=runs.transition) as transition:
            with self.assertRaises(ResearchSnapshotInvalid):
                repo.save_and_transition(self.run, snapshot)
            transition.assert_not_called()
        self.open.assert_not_called()
        self.conn.transaction.assert_not_called()
        self.conn.execute.assert_not_called()

    def test_unchecked_snapshot_rejected_before_connection(self):
        macro = self.snapshot.macro
        broken = replace(macro, resolution=replace(macro.resolution, exclusions=()))
        self.assert_rejected_before_connection(self.snapshot.model_copy(update={"macro": broken}))

    def test_missing_diagnostics_cannot_be_persisted(self):
        broken = replace(self.snapshot.market, diagnostics=())
        self.assert_rejected_before_connection(self.snapshot.model_copy(update={"market": broken}))

    def test_saved_payload_must_pass_recovery_validation(self):
        # Even valid input objects cannot authorize an invalid serialized payload.
        data = json.loads(serialize_snapshot(self.snapshot))
        del data["news"]["diagnostics"]
        with patch.object(repo, "serialize_snapshot", return_value=encode(data)):
            self.assert_rejected_before_connection(self.snapshot)
        repo.save_and_transition(self.run, self.snapshot)
        key, version, schema, raw, checksum = self.conn.execute.call_args.args[1]
        restored = deserialize_snapshot(raw, checksum, schema_version=schema)
        self.assertEqual((key, version), (restored.context.run_id, restored.context.context_version))
        self.assertEqual(restored, self.snapshot)
        self.assertEqual(raw, serialize_snapshot(self.snapshot))

    def test_one_guarded_transaction(self):
        result = repo.save_and_transition(self.run, self.snapshot)
        self.assertEqual(result.status, S.RESEARCHING)
        self.open.assert_called_once()
        self.conn.transaction.assert_called_once()
        self.cursor.execute.assert_called_once()
        self.assertEqual(self.cursor.execute.call_args.args[1], ("RESEARCHING", 0, SOURCE, "COLLECTING", 1))
        params = self.conn.execute.call_args.args[1]
        self.assertEqual(params[:3], (SOURCE, 1, 1))
        self.assertEqual(deserialize_snapshot(*params[3:]), self.snapshot)
        self.conn.transaction.return_value.__exit__.assert_called_once_with(None, None, None)

    def test_serialization_before_connection(self):
        with patch.object(repo, "serialize_snapshot", side_effect=ResearchSnapshotInvalid()):
            with self.assertRaises(ResearchSnapshotInvalid):
                repo.save_and_transition(self.run, self.snapshot)
        self.open.assert_not_called()

    def test_mismatched_run_before_connection(self):
        for change in [dict(context_version=2), dict(timeframe="1d"), dict(objective="other")]:
            with self.assertRaises(ResearchSnapshotInvalid):
                repo.save_and_transition(self.run.model_copy(update=change), self.snapshot)
        self.open.assert_not_called()

    def test_stale_update_blocks_insert(self):
        self.cursor.fetchone.return_value = None
        with self.assertRaises(runs.ResearchConflict):
            repo.save_and_transition(self.run, self.snapshot)
        self.conn.execute.assert_not_called()

    def test_scope_changed_during_save(self):
        self.row["objective"] = "other"
        with self.assertRaises(runs.ResearchConflict):
            repo.save_and_transition(self.run, self.snapshot)
        self.conn.execute.assert_not_called()

    def test_insert_conflict_unwinds_transaction(self):
        self.conn.execute.side_effect = psycopg.errors.UniqueViolation()
        with self.assertRaises(runs.ResearchConflict):
            repo.save_and_transition(self.run, self.snapshot)
        self.assertIs(self.conn.transaction.return_value.__exit__.call_args.args[0],
                      psycopg.errors.UniqueViolation)

    def test_commit_error_does_not_release_context(self):
        self.conn.transaction.return_value.__exit__.side_effect = psycopg.OperationalError()
        with patch.object(runs, "get", return_value=self.run), self.assertRaises(DatabaseUnavailable):
            prepare_research_data(SOURCE, scope(), expected_context_version=1, **batches())

    def test_recovery_read_only_no_pipeline(self):
        for name in ("app.data.quality_service.evaluate_data_quality",
                     "app.data.providers.sample.build_sample_registry",
                     "app.data.normalization.normalize_market_bar",
                     "app.data.duplicates._resolve", "app.data.revisions.select_macro_revisions",
                     "app.data.registry.ProviderRegistry.resolve"):
            self.enterContext(patch(name, side_effect=AssertionError(name)))
        result = self.recover()
        self.assertEqual(result.context, self.snapshot.context)
        self.assertEqual(result.quality, self.snapshot.quality)
        self.assertIs(result.context.bundle, result.quality.bundle)
        self.cursor.execute.assert_called_once()
        self.assertEqual(self.cursor.execute.call_args.args[1], (1, SOURCE))
        self.conn.execute.assert_not_called()

    def test_missing_run(self):
        self.cursor.fetchone.return_value = None
        with self.assertRaises(RunNotFound):
            self.recover()

    def test_missing_snapshot(self):
        self.row["schema_version"] = None
        with self.assertRaises(ResearchSnapshotNotFound):
            self.recover()

    def test_wrong_state_or_version(self):
        for status in S:
            if status != S.RESEARCHING:
                self.row["status"] = status
                with self.assertRaises(InvalidTransition):
                    self.recover()
        self.row.update(status=S.RESEARCHING, context_version=2)
        with self.assertRaises(runs.ResearchConflict):
            self.recover()

    def test_wrong_payload_identity(self):
        for key, value in (("run_id", "00000000-0000-0000-0000-000000000011"), ("context_version", 2)):
            data = json.loads(serialize_snapshot(self.snapshot))
            data["context"][key] = value
            raw = encode(data)
            self.row.update(payload=raw, payload_sha256=snapshot_digest(raw))
            with self.assertRaises(ResearchSnapshotInvalid):
                self.recover()

    def test_wrong_scope(self):
        for name, value in (("objective", "other"), ("universe", ["B"]), ("timeframe", "1d")):
            previous = self.row[name]
            self.row[name] = value
            with self.assertRaises(ResearchSnapshotInvalid):
                self.recover()
            self.row[name] = previous
