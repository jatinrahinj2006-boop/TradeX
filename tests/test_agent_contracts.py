"""Contract and evidence tests using a real historical snapshot fixture."""
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, timedelta
from decimal import Decimal
from uuid import UUID
import unittest

from pydantic import ValidationError

from app.agents.base import AgentOutputError
from app.agents.evidence import build_catalogue, index_catalogue, project
from app.agents.validation import validate_findings
from app.data.registry import Category
from app.schemas.agents import (
    EXECUTION_ORDER, AgentExecutionBatch, AgentExecutionStatus as Status, AgentInput,
    AgentResult, AgentType, EvidenceReference, FailureCode, FindingDraft,
)
from tests.test_research_snapshot import sample


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = sample()
        self.context = project(self.snapshot.context)
        self.refs = build_catalogue(self.context)
        self.issued = index_catalogue(self.refs)
        self.request = AgentInput(AgentType.HYPOTHESIS, self.context, self.refs)
        self.draft = FindingDraft(claim="Observed", evidence_refs=self.refs, confidence=Decimal("0.700"))
        self.scope = dict(run_id=self.context.run_id, context_version=1)

    def accept(self, *items, version="v1", request=None):
        return validate_findings(items, request or self.request, version, self.issued)

    def test_exact_roles(self):
        self.assertEqual(tuple(r.value for r in EXECUTION_ORDER), (
            "HYPOTHESIS", "MARKET_REGIME", "SIGNAL_DISCOVERY", "RISK_RESEARCH",
            "EVENT_INTERPRETATION", "STRATEGY_CRITIC"))
        self.assertEqual(set(AgentType), set(EXECUTION_ORDER))

    def test_projection_uses_accepted_records_only(self):
        self.assertIs(self.context.market, self.snapshot.context.bundle.market)
        self.assertEqual(len(self.context.market), 1)
        self.assertEqual(self.context.news, ())
        for name in ("quality", "quality_report", "bundle", "issues", "exclusions", "resolution"):
            self.assertFalse(hasattr(self.context, name))

    def test_exact_macro_revision(self):
        ref, = [r for r in self.refs if r.category == Category.MACRO]
        self.assertEqual(ref.revision_number, self.context.macro[0].revision_number)
        self.assertGreater(ref.revision_number, 1)
        self.assertEqual(ref.source_reference, self.context.macro[0].source_reference)

    def test_portfolio_snapshots_have_distinct_identities(self):
        refs = [r for r in self.refs if r.category == Category.PORTFOLIO]
        self.assertEqual(len({r.observation_digest for r in refs}), 2)

    def test_precision_and_utc(self):
        self.assertEqual(str(self.context.market[0].close_price), "11.1234567890123456789000")
        self.assertTrue(all(r.available_at.tzinfo is UTC for r in self.refs))
        self.assertEqual(str(self.accept(self.draft)[0].confidence), "0.700")

    def test_digest_preserves_decimal_scale(self):
        bar = self.context.market[0]
        changed = bar.model_copy(update={"close_price": Decimal(str(bar.close_price) + "0")})
        self.assertEqual(changed, bar)
        ref = build_catalogue(replace(self.context, market=(changed,)))[0]
        self.assertNotEqual(ref.observation_digest, self.refs[0].observation_digest)

    def test_catalogue_deterministic(self):
        self.assertEqual(build_catalogue(project(sample().context)), self.refs)

    def test_frozen_projection_and_refs(self):
        with self.assertRaises(FrozenInstanceError):
            self.context.objective = "other"
        with self.assertRaises(ValidationError):
            self.refs[0].source_reference = "other"
        with self.assertRaises(FrozenInstanceError):
            self.request.catalogue = ()

    def test_window_bounds_inclusive(self):
        window = self.context.window
        for stamp in (window.range_start, window.as_of):
            EvidenceReference(**(dict(self.refs[0]) | {"available_at": stamp}))

    def test_window_outside_rejected(self):
        window = self.context.window
        delta = timedelta(microseconds=1)
        for stamp in (window.range_start - delta, window.as_of + delta, window.as_of.replace(tzinfo=None)):
            with self.subTest(stamp=stamp), self.assertRaises(ValidationError):
                EvidenceReference(**(dict(self.refs[0]) | {"available_at": stamp}))

    def test_confidence_limits(self):
        for value in (None, Decimal("0"), Decimal("1.000")):
            FindingDraft(claim="ok", evidence_refs=self.refs, confidence=value)
        for value in (True, 0.1, Decimal("-0.1"), Decimal("1.001"), Decimal("0.1234"),
                      Decimal("NaN"), Decimal("Infinity")):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                FindingDraft(claim="bad", evidence_refs=self.refs, confidence=value)

    def test_claim_bounds(self):
        for text in (" ", "", "A" * 4001, "a\x00b"):
            with self.assertRaises(ValidationError):
                FindingDraft(claim=text, evidence_refs=self.refs)

    def test_framework_fields_forbidden(self):
        with self.assertRaises(ValidationError):
            FindingDraft(claim="bad", evidence_refs=self.refs, run_id=self.context.run_id)

    def test_empty_and_duplicate_citations(self):
        for refs in ((), self.refs * 2, self.refs * 26):
            with self.assertRaises(ValidationError):
                FindingDraft(claim="bad", evidence_refs=refs)

    def test_duplicate_upstream_refs(self):
        with self.assertRaises(ValidationError):
            FindingDraft(claim="bad", evidence_refs=self.refs, related_finding_ids=(UUID(int=1),) * 2)

    def test_copied_or_reconstructed_refs_rejected(self):
        for ref in (self.refs[0].model_copy(), EvidenceReference(**dict(self.refs[0]))):
            with self.assertRaises(AgentOutputError):
                self.accept(FindingDraft(claim="copy", evidence_refs=(ref,)))

    def test_changed_issued_object_rejected(self):
        object.__setattr__(self.refs[0], "source_reference", "altered")
        with self.assertRaises(AgentOutputError):
            self.accept(self.draft)

    def test_modified_reference_rejected(self):
        changes = dict(category=Category.NEWS, source_id=UUID(int=9), source_reference="other",
                       observation_digest="0" * 64, revision_number=99,
                       available_at=self.context.window.as_of + timedelta(days=1),
                       run_id=UUID(int=8), context_version=2,
                       window=self.context.window.model_copy(update={"range_start": self.context.window.as_of}))
        for key, value in changes.items():
            with self.subTest(field=key), self.assertRaises(AgentOutputError):
                altered = self.refs[0].model_copy(update={key: value})
                self.accept(self.draft.model_copy(update={"evidence_refs": (altered,)}))

    def test_unchecked_draft_revalidated(self):
        for update in ({"claim": ""}, {"confidence": 0.9}, {"extra": "fake"}, {"evidence_refs": ()}):
            with self.assertRaises(AgentOutputError):
                self.accept(self.draft.model_copy(update=update))

    def test_unknown_upstream(self):
        with self.assertRaises(AgentOutputError):
            self.accept(self.draft.model_copy(update={"related_finding_ids": (UUID(int=2),)}))

    def test_canonical_ids(self):
        reversed_refs = self.draft.model_copy(update={"evidence_refs": self.refs[::-1]})
        self.assertEqual(self.accept(self.draft), self.accept(reversed_refs))
        self.assertEqual(self.accept(self.draft)[0].finding_id.version, 5)

    def test_id_changes_with_content_role_and_version(self):
        items = (self.accept(self.draft), self.accept(self.draft, version="v2"),
                 self.accept(self.draft.model_copy(update={"claim": "changed"})),
                 self.accept(self.draft, request=replace(self.request, agent_type=AgentType.MARKET_REGIME)))
        self.assertEqual(len({items[0].finding_id for items in items}), 4)

    def test_duplicate_finding_ids(self):
        with self.assertRaises(AgentOutputError):
            self.accept(self.draft, self.draft.model_copy(update={"evidence_refs": self.refs[::-1]}))

    def test_no_findings_on_failure(self):
        with self.assertRaises(ValidationError):
            AgentResult(**self.scope, agent_type=AgentType.HYPOTHESIS, agent_version="v1",
                        status=Status.FAILED, findings=self.accept(self.draft),
                        failure_code=FailureCode.EXECUTION_FAILED)

    def test_status_code_consistency(self):
        for status, code in ((Status.FAILED, None), (Status.SUCCESS, FailureCode.INVALID_OUTPUT),
                             (Status.SKIPPED, FailureCode.EXECUTION_FAILED)):
            with self.assertRaises(ValidationError):
                AgentResult(**self.scope, agent_type=AgentType.HYPOTHESIS, agent_version="v1",
                            status=status, failure_code=code)

    def test_batch_requires_six_ordered_results(self):
        results = tuple(AgentResult(**self.scope, agent_type=r, agent_version="v1",
                                    status=Status.SUCCESS) for r in EXECUTION_ORDER)
        for invalid in (results[:-1], results[::-1], results + results):
            with self.assertRaises(ValidationError):
                AgentExecutionBatch(**self.scope, results=invalid, as_of=self.context.window.as_of,
                                    data_mode=self.context.window.data_mode)
