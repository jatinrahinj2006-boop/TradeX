"""Explicit readiness/export provenance contract for proposal handoffs.

Standalone ``StrategyProposal v1`` JSON does NOT prove READY eligibility.
Callers must wrap raw proposal payloads in a :class:`TrustedProposalHandoff`
supplied by a trusted producer/reviewer boundary, or construct one from a full
verified READY ``Readiness`` envelope via
:meth:`TrustedProposalHandoff.from_ready_envelope`. The adapter rejects missing,
unverified, or non-READY handoffs.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping

from backtesting.models import freeze_value

from .exceptions import UntrustedHandoffError

ALLOWED_READINESS_STATUSES = frozenset({"READY"})


def _require_non_empty_str(value: Any, *, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise UntrustedHandoffError(f"{field_name} must be a non-empty string")
    return value.strip()


@dataclass(frozen=True)
class TrustedProposalHandoff:
    """Immutable, explicitly verified handoff carrying a StrategyProposal payload."""

    proposal: Mapping[str, Any]
    readiness_status: str
    source_system: str
    exported_by: str
    exported_at: datetime
    is_trusted: bool = True
    readiness_reference: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.proposal, Mapping):
            raise UntrustedHandoffError("proposal must be a JSON object mapping")
        if self.is_trusted is not True:
            raise UntrustedHandoffError(
                "proposal handoff is not marked trusted; refusing adaptation"
            )
        status = _require_non_empty_str(
            self.readiness_status, field_name="readiness_status"
        ).upper()
        if status not in ALLOWED_READINESS_STATUSES:
            raise UntrustedHandoffError(
                f"proposal readiness_status {self.readiness_status!r} is not eligible; "
                f"expected one of {sorted(ALLOWED_READINESS_STATUSES)}"
            )
        object.__setattr__(self, "readiness_status", status)
        object.__setattr__(
            self,
            "source_system",
            _require_non_empty_str(self.source_system, field_name="source_system"),
        )
        object.__setattr__(
            self,
            "exported_by",
            _require_non_empty_str(self.exported_by, field_name="exported_by"),
        )
        if not isinstance(self.exported_at, datetime) or self.exported_at.tzinfo is None:
            raise UntrustedHandoffError("exported_at must be a timezone-aware datetime")
        if self.readiness_reference is not None:
            object.__setattr__(
                self,
                "readiness_reference",
                _require_non_empty_str(
                    self.readiness_reference, field_name="readiness_reference"
                ),
            )
        object.__setattr__(self, "proposal", freeze_value(dict(self.proposal)))

    @classmethod
    def from_ready_envelope(
        cls,
        envelope: Mapping[str, Any],
        *,
        source_system: str,
        exported_by: str,
        exported_at: datetime,
        readiness_reference: str | None = None,
    ) -> "TrustedProposalHandoff":
        """Build a trusted handoff from a full verified READY envelope.

        The envelope must be the Member 2-style review ``Readiness`` mapping
        containing status, eligibility, verdict, reasons, missing, and nested
        proposal fields. Raw proposal JSON strings or raw proposal mappings are
        rejected; they do not carry sufficient readiness provenance.
        """

        if not isinstance(envelope, Mapping):
            raise UntrustedHandoffError(
                "ready envelope must be a mapping; raw proposal JSON is not accepted"
            )
        required_fields = (
            "status",
            "eligible_for_backtesting",
            "critic_verdict",
            "reasons",
            "missing",
            "proposal",
        )
        missing_fields = [field for field in required_fields if field not in envelope]
        if missing_fields:
            raise UntrustedHandoffError(
                f"ready envelope missing required field(s): {missing_fields}; "
                "raw proposal mappings are not accepted"
            )
        status = envelope["status"]
        if status != "READY":
            raise UntrustedHandoffError(
                f"ready envelope status {status!r} is not READY"
            )
        eligible = envelope["eligible_for_backtesting"]
        if eligible is not True:
            raise UntrustedHandoffError(
                "ready envelope eligible_for_backtesting must be exactly True"
            )
        critic_verdict = envelope["critic_verdict"]
        if critic_verdict != "APPROVE":
            raise UntrustedHandoffError(
                f"ready envelope critic_verdict {critic_verdict!r} is not APPROVE"
            )
        reasons = envelope["reasons"]
        if not isinstance(reasons, list) or reasons:
            raise UntrustedHandoffError(
                "ready envelope reasons must be an empty list"
            )
        missing = envelope["missing"]
        if not isinstance(missing, list) or missing:
            raise UntrustedHandoffError(
                "ready envelope missing must be an empty list"
            )
        proposal = envelope["proposal"]
        if not isinstance(proposal, Mapping):
            raise UntrustedHandoffError(
                "ready envelope proposal must be a JSON object mapping"
            )
        proposal_verdict = proposal.get("critic_verdict")
        if proposal_verdict != "APPROVE":
            raise UntrustedHandoffError(
                f"ready envelope proposal critic_verdict {proposal_verdict!r} "
                "is not APPROVE"
            )
        return cls(
            proposal=proposal,
            readiness_status="READY",
            source_system=source_system,
            exported_by=exported_by,
            exported_at=exported_at,
            is_trusted=True,
            readiness_reference=readiness_reference,
        )

    def to_provenance(self) -> dict[str, Any]:
        """Return a JSON-serializable provenance summary."""

        return {
            "readiness_status": self.readiness_status,
            "source_system": self.source_system,
            "exported_by": self.exported_by,
            "exported_at": self.exported_at.isoformat(),
            "readiness_reference": self.readiness_reference,
            "is_trusted": self.is_trusted,
        }


def verify_handoff(handoff: Any) -> TrustedProposalHandoff:
    """Reject raw dicts or unverified objects; require a TrustedProposalHandoff."""

    if not isinstance(handoff, TrustedProposalHandoff):
        raise UntrustedHandoffError(
            "expected TrustedProposalHandoff with verified READY provenance; "
            f"standalone proposal JSON is not accepted (got {type(handoff).__name__})"
        )
    if handoff.is_trusted is not True:
        raise UntrustedHandoffError("proposal handoff is marked untrusted")
    if handoff.readiness_status not in ALLOWED_READINESS_STATUSES:
        raise UntrustedHandoffError(
            f"proposal readiness_status {handoff.readiness_status!r} is not READY"
        )
    return handoff
