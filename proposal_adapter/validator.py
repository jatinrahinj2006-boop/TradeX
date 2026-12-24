"""Independent validator for StrategyProposal v1 payloads.

Validates every required field, type, numeric finiteness, feature metadata
definition, and rule tree against the canonical v1 contract without depending
on Pydantic, FastAPI, or AI orchestration packages.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Mapping

from backtesting.models import freeze_value, serialize

from .exceptions import ProposalValidationError
from .features import FeatureDefinition, FeatureRegistry
from .rules import CompiledCondition, compile_condition

SUPPORTED_VERSION = "v1"

_TIMEFRAME_UNIT_SECONDS = {
    "m": 60.0,
    "min": 60.0,
    "minute": 60.0,
    "minutes": 60.0,
    "minutely": 60.0,
    "h": 3600.0,
    "hr": 3600.0,
    "hour": 3600.0,
    "hours": 3600.0,
    "hourly": 3600.0,
    "d": 86400.0,
    "day": 86400.0,
    "days": 86400.0,
    "daily": 86400.0,
    "w": 604800.0,
    "week": 604800.0,
    "weeks": 604800.0,
    "weekly": 604800.0,
}

_TIMEFRAME_TOKEN_RE = re.compile(
    r"(\d+)(minutes?|min|m|hours?|hr|h|days?|d|weeks?|w)"
)


def parse_timeframe_seconds(timeframe: str) -> float:
    """Parse a canonical v1 timeframe such as ``1d``, ``4h``, or ``15m``."""

    if not isinstance(timeframe, str) or not timeframe.strip():
        raise ProposalValidationError("timeframe must be a non-empty string")
    normalized = timeframe.strip().lower().replace(" ", "")
    if normalized in _TIMEFRAME_UNIT_SECONDS:
        return _TIMEFRAME_UNIT_SECONDS[normalized]

    matches = list(_TIMEFRAME_TOKEN_RE.finditer(normalized))
    if not matches or "".join(match.group(0) for match in matches) != normalized:
        raise ProposalValidationError(
            f"unsupported timeframe {timeframe!r}; expected a positive duration "
            "with units m, h, d, or w (for example '15m', '4h', '1d', '1w')"
        )
    total_seconds = 0.0
    for match in matches:
        count = int(match.group(1))
        unit = match.group(2)
        if count <= 0:
            raise ProposalValidationError(
                f"unsupported timeframe {timeframe!r}; duration must be positive"
            )
        total_seconds += count * _TIMEFRAME_UNIT_SECONDS[unit]
    return total_seconds

REQUIRED_PROPOSAL_FIELDS = (
    "strategy_id",
    "proposal_version",
    "strategy_name",
    "hypothesis",
    "instrument_scope",
    "timeframe",
    "entry_conditions",
    "exit_conditions",
    "parameters",
    "position_sizing_assumptions",
    "stop_conditions",
    "risk_controls",
    "evidence_refs",
    "assumptions",
    "uncertainty",
    "warnings",
    "critic_verdict",
)

ALLOWED_PROPOSAL_FIELDS = frozenset(REQUIRED_PROPOSAL_FIELDS)


def _require_non_empty_str(value: Any, *, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ProposalValidationError(f"{field_name} must be a non-empty string")
    return value.strip()


def _require_str_list(
    value: Any, *, field_name: str, min_length: int = 0
) -> tuple[str, ...]:
    if not isinstance(value, (list, tuple)):
        raise ProposalValidationError(f"{field_name} must be a list of strings")
    if len(value) < min_length:
        raise ProposalValidationError(
            f"{field_name} must contain at least {min_length} item(s)"
        )
    out: list[str] = []
    for idx, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            raise ProposalValidationError(
                f"{field_name}[{idx}] must be a non-empty string"
            )
        out.append(item.strip())
    return tuple(out)


def _validate_parameters(value: Any) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ProposalValidationError("parameters must be a mapping")
    for key, val in value.items():
        if not isinstance(key, str) or not key.strip():
            raise ProposalValidationError("parameter keys must be non-empty strings")
        if isinstance(val, bool):
            continue
        if isinstance(val, (int, float)):
            if not math.isfinite(float(val)):
                raise ProposalValidationError(
                    f"parameter {key!r} must be finite, got {val!r}"
                )
        elif isinstance(val, str):
            if not val.strip():
                raise ProposalValidationError(
                    f"string parameter {key!r} must be non-empty"
                )
        else:
            raise ProposalValidationError(
                f"parameter {key!r} has unsupported type {type(val).__name__}"
            )
    return freeze_value(dict(value))


@dataclass(frozen=True)
class ValidatedStrategyProposal:
    """Immutable, strictly validated StrategyProposal v1 object."""

    strategy_id: str
    proposal_version: str
    strategy_name: str
    instrument_scope: tuple[str, ...]
    timeframe: str
    entry_condition: CompiledCondition
    exit_condition: CompiledCondition
    stop_conditions: tuple[CompiledCondition, ...]
    feature_definitions: Mapping[str, FeatureDefinition]
    parameters: Mapping[str, Any]
    critic_verdict: str
    position_sizing_assumptions: tuple[str, ...]
    risk_controls: tuple[str, ...]
    warnings: tuple[str, ...]
    hypothesis: Mapping[str, Any] = field(
        default_factory=lambda: freeze_value({})
    )
    evidence_refs: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = ()
    uncertainty: tuple[str, ...] = ()

    @property
    def timeframe_seconds(self) -> float:
        """Duration represented by :attr:`timeframe` in seconds."""

        return parse_timeframe_seconds(self.timeframe)

    @property
    def max_warmup_bars(self) -> int:
        """Maximum warm-up bar index across all registered features."""

        if not self.feature_definitions:
            return 0
        return max(d.lookback_bars for d in self.feature_definitions.values())

    def to_provenance(self) -> dict[str, Any]:
        return {
            "proposal_id": self.strategy_id,
            "strategy_id": self.strategy_id,
            "strategy_name": self.strategy_name,
            "proposal_version": self.proposal_version,
            "instrument_scope": list(self.instrument_scope),
            "timeframe": self.timeframe,
            "critic_verdict": self.critic_verdict,
            "feature_definitions": {
                fid: defn.to_dict()
                for fid, defn in sorted(self.feature_definitions.items())
            },
            "entry_condition": self.entry_condition.to_dict(),
            "exit_condition": self.exit_condition.to_dict(),
            "stop_conditions": [s.to_dict() for s in self.stop_conditions],
            "position_sizing_assumptions_descriptive_only": list(
                self.position_sizing_assumptions
            ),
            "risk_controls_descriptive_only": list(self.risk_controls),
            "hypothesis": serialize(self.hypothesis),
            "parameters": serialize(self.parameters),
            "evidence_refs": list(self.evidence_refs),
            "assumptions": list(self.assumptions),
            "uncertainty": list(self.uncertainty),
            "warnings": list(self.warnings),
            "indicator_warmup_bars": {
                fid: defn.lookback_bars
                for fid, defn in sorted(self.feature_definitions.items())
            },
            "max_warmup_bars": self.max_warmup_bars,
        }


def validate_proposal(
    raw: Any,
    *,
    feature_registry: FeatureRegistry | None = None,
) -> ValidatedStrategyProposal:
    """Independently validate a standalone StrategyProposal v1 mapping."""

    if not isinstance(raw, Mapping):
        raise ProposalValidationError(
            f"proposal must be a JSON object mapping, got {type(raw).__name__}"
        )

    missing = [field for field in REQUIRED_PROPOSAL_FIELDS if field not in raw]
    if missing:
        raise ProposalValidationError(
            f"proposal missing required field(s): {missing}"
        )
    extra = sorted(set(raw.keys()) - ALLOWED_PROPOSAL_FIELDS)
    if extra:
        raise ProposalValidationError(
            f"proposal contains unexpected field(s): {extra}"
        )

    version = _require_non_empty_str(
        raw["proposal_version"], field_name="proposal_version"
    )
    if version != SUPPORTED_VERSION:
        raise ProposalValidationError(
            f"unsupported proposal_version {version!r}; only {SUPPORTED_VERSION!r} is supported"
        )

    strategy_id = _require_non_empty_str(raw["strategy_id"], field_name="strategy_id")
    strategy_name = _require_non_empty_str(
        raw["strategy_name"], field_name="strategy_name"
    )
    if not isinstance(raw["hypothesis"], Mapping):
        raise ProposalValidationError("hypothesis must be an object mapping")
    hypothesis = raw["hypothesis"]

    instrument_scope = _require_str_list(
        raw["instrument_scope"], field_name="instrument_scope", min_length=1
    )
    timeframe = _require_non_empty_str(raw["timeframe"], field_name="timeframe")
    parse_timeframe_seconds(timeframe)
    critic_verdict = _require_non_empty_str(
        raw["critic_verdict"], field_name="critic_verdict"
    )

    if "instrument_scope" in hypothesis:
        hypothesis_scope = _require_str_list(
            hypothesis["instrument_scope"],
            field_name="hypothesis.instrument_scope",
            min_length=1,
        )
        if set(hypothesis_scope) != set(instrument_scope):
            raise ProposalValidationError(
                "hypothesis.instrument_scope must match top-level instrument_scope"
            )
    if "timeframe" in hypothesis:
        hypothesis_timeframe = _require_non_empty_str(
            hypothesis["timeframe"], field_name="hypothesis.timeframe"
        )
        if hypothesis_timeframe != timeframe:
            raise ProposalValidationError(
                "hypothesis.timeframe must match top-level timeframe"
            )
    if "confidence" in hypothesis:
        confidence = hypothesis["confidence"]
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
            raise ProposalValidationError(
                "hypothesis.confidence must be a finite number between 0 and 1"
            )
        if not math.isfinite(float(confidence)) or not 0.0 <= float(confidence) <= 1.0:
            raise ProposalValidationError(
                "hypothesis.confidence must be a finite number between 0 and 1"
            )

    parameters = _validate_parameters(raw["parameters"])
    registry = feature_registry if feature_registry is not None else FeatureRegistry()
    feature_defs = registry.parse_definitions(parameters)

    entry_cond = compile_condition(
        raw["entry_conditions"],
        known_features=set(feature_defs.keys()),
        context="entry_conditions",
    )
    exit_cond = compile_condition(
        raw["exit_conditions"],
        known_features=set(feature_defs.keys()),
        context="exit_conditions",
    )

    raw_stops = raw["stop_conditions"]
    if not isinstance(raw_stops, (list, tuple)):
        raise ProposalValidationError("stop_conditions must be a list of conditions")
    stop_conds = tuple(
        compile_condition(
            cond,
            known_features=set(feature_defs.keys()),
            context=f"stop_conditions[{idx}]",
        )
        for idx, cond in enumerate(raw_stops)
    )

    # Validate descriptive string lists (never parsed into executable rules).
    sizing_assumptions = _require_str_list(
        raw["position_sizing_assumptions"], field_name="position_sizing_assumptions"
    )
    risk_controls = _require_str_list(raw["risk_controls"], field_name="risk_controls")
    evidence_refs = _require_str_list(raw["evidence_refs"], field_name="evidence_refs")
    assumptions = _require_str_list(raw["assumptions"], field_name="assumptions")
    uncertainty = _require_str_list(raw["uncertainty"], field_name="uncertainty")
    warnings = _require_str_list(raw["warnings"], field_name="warnings")

    return ValidatedStrategyProposal(
        strategy_id=strategy_id,
        proposal_version=version,
        strategy_name=strategy_name,
        instrument_scope=instrument_scope,
        timeframe=timeframe,
        entry_condition=entry_cond,
        exit_condition=exit_cond,
        stop_conditions=stop_conds,
        feature_definitions=freeze_value(feature_defs),
        parameters=parameters,
        critic_verdict=critic_verdict,
        position_sizing_assumptions=sizing_assumptions,
        risk_controls=risk_controls,
        warnings=warnings,
        hypothesis=freeze_value(dict(hypothesis)),
        evidence_refs=evidence_refs,
        assumptions=assumptions,
        uncertainty=uncertainty,
    )
