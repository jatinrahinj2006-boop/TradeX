"""StrategyProposal v1 → SignalSeries and event-driven Strategy adapter.

Frozen v1 evaluation semantics:
- Level-triggered evaluation after each completed bar (no implicit crossover).
- Nested AND/OR groups evaluate against the same completed bar's feature values.
- Position state rules:
  * Flat + entry true -> BUY
  * Long + stop true  -> SELL (stop takes precedence over normal exit)
  * Long + exit true  -> SELL
  * Otherwise         -> HOLD
- No pyramiding and no same-bar re-entry.
- Signals generated at bar close ``i`` are eligible no earlier than bar ``i + 1``.

Execution-state safeguard:
- ``compile_proposal_to_signal_series`` emits an immutable ``SignalSeries`` for
  ``ScheduledSignalStrategy``. Because ``ScheduledSignalStrategy`` flips an
  internal ``_long_intent`` flag on BUY before knowing whether the order fills at
  the next bar open, scheduled replay assumes fills succeed.
- ``ProposalRuleStrategy`` evaluates the exact same validated rules and causal
  features bar-by-bar using authoritative ``StrategyContext.position_quantity``,
  avoiding state divergence when orders are rejected (e.g., insufficient cash).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from backtesting.data.validator import ValidatedMarketData
from backtesting.exceptions import SignalPlanError
from backtesting.models import Signal, SignalAction
from backtesting.strategy.base import StrategyContext
from backtesting.strategy.signal_plan import SignalPlan, SignalSeries

from .exceptions import ProposalValidationError
from .features import FeatureRegistry
from .provenance import TrustedProposalHandoff, verify_handoff
from .sizing import FixedQuantitySizing
from .validator import (
    ValidatedStrategyProposal,
    parse_timeframe_seconds,
    validate_proposal,
)

SIGNAL_SEMANTICS = {
    "evaluation": "level_triggered_bar_close",
    "crossover_detection": False,
    "stop_precedence": "stop_before_exit",
    "pyramiding": False,
    "same_bar_reentry": False,
    "execution_boundary": "next_bar_open",
    "warmup_nan_policy": "never_triggers_condition",
    "ret_stop_semantics": (
        "close_detected_one_bar_close_to_close_return_independent_of_entry_price"
    ),
}


def load_proposal_json(source: str | Path) -> dict[str, Any]:
    """Load a raw StrategyProposal JSON object from a file path or JSON string."""

    if isinstance(source, Path):
        text = source.read_text(encoding="utf-8")
    elif isinstance(source, str):
        candidate = Path(source)
        if "\n" not in source and len(source) < 512 and candidate.is_file():
            text = candidate.read_text(encoding="utf-8")
        else:
            text = source
    else:
        raise ProposalValidationError("source must be a JSON string or Path")
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ProposalValidationError(f"invalid proposal JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ProposalValidationError("proposal JSON root must be an object")
    return parsed


def _check_instrument_scope(
    proposal: ValidatedStrategyProposal, symbol: str
) -> None:
    if symbol not in proposal.instrument_scope:
        raise ProposalValidationError(
            f"dataset symbol {symbol!r} is not within proposal instrument_scope "
            f"{list(proposal.instrument_scope)}"
        )


def _check_timeframe(
    proposal: ValidatedStrategyProposal, validated: ValidatedMarketData
) -> None:
    observed_seconds = validated.snapshot.bar_interval_seconds
    if observed_seconds is None:
        return
    expected_seconds = parse_timeframe_seconds(proposal.timeframe)
    if not math.isclose(
        float(observed_seconds), expected_seconds, rel_tol=1e-6, abs_tol=1e-9
    ):
        raise ProposalValidationError(
            f"dataset bar interval {float(observed_seconds):g}s does not match "
            f"proposal timeframe {proposal.timeframe!r} ({expected_seconds:g}s)"
        )


def _evaluate_bar_action(
    proposal: ValidatedStrategyProposal,
    feature_values: Mapping[str, float],
    *,
    is_long: bool,
) -> tuple[SignalAction, str]:
    """Apply frozen v1 position-state transition rules for one completed bar."""

    if is_long:
        for idx, stop_cond in enumerate(proposal.stop_conditions):
            if stop_cond.evaluate(feature_values):
                return SignalAction.SELL, f"stop_condition[{idx}]"
        if proposal.exit_condition.evaluate(feature_values):
            return SignalAction.SELL, "exit_condition"
        return SignalAction.HOLD, "hold_long"

    if proposal.entry_condition.evaluate(feature_values):
        return SignalAction.BUY, "entry_condition"
    return SignalAction.HOLD, "hold_flat"


def _compute_feature_matrix(
    proposal: ValidatedStrategyProposal,
    close_values: np.ndarray,
    registry: FeatureRegistry,
) -> dict[str, np.ndarray]:
    return {
        fid: registry.compute(defn, close_values)
        for fid, defn in sorted(proposal.feature_definitions.items())
    }


def _build_provenance(
    handoff: TrustedProposalHandoff,
    proposal: ValidatedStrategyProposal,
    sizing: FixedQuantitySizing,
    *,
    data_sha256: str,
    bar_count: int,
    adapter_mode: str,
) -> dict[str, Any]:
    return {
        "adapter": "proposal_adapter.v1",
        "adapter_mode": adapter_mode,
        "proposal": proposal.to_provenance(),
        "handoff": handoff.to_provenance(),
        "sizing": sizing.to_dict(),
        "signal_semantics": dict(SIGNAL_SEMANTICS),
        "data_sha256": data_sha256,
        "bar_count": bar_count,
        "scheduled_replay_assumption": (
            "static SignalSeries assumes BUY/SELL intents fill when transitioning "
            "scheduled position state; use ProposalRuleStrategy for authoritative "
            "actual-position-state evaluation when orders may be rejected"
        ),
    }


def compile_proposal_to_signal_series(
    handoff: TrustedProposalHandoff,
    data: ValidatedMarketData,
    sizing: FixedQuantitySizing,
    *,
    feature_registry: FeatureRegistry | None = None,
    include_hold: bool = True,
) -> SignalSeries:
    """Translate a trusted StrategyProposal v1 handoff into an immutable SignalSeries."""

    verified = verify_handoff(handoff)
    if not isinstance(data, ValidatedMarketData):
        raise SignalPlanError("data must be a ValidatedMarketData instance")
    if not isinstance(sizing, FixedQuantitySizing):
        raise ProposalValidationError("sizing must be a FixedQuantitySizing instance")

    registry = feature_registry if feature_registry is not None else FeatureRegistry()
    proposal = validate_proposal(verified.proposal, feature_registry=registry)
    _check_instrument_scope(proposal, data.snapshot.symbol)
    _check_timeframe(proposal, data)

    frame = data.frame
    close_values = frame["close"].to_numpy(dtype=float)
    timestamps = frame["timestamp"]
    row_count = len(frame)

    feature_matrix = _compute_feature_matrix(proposal, close_values, registry)
    provenance = _build_provenance(
        verified,
        proposal,
        sizing,
        data_sha256=data.snapshot.sha256,
        bar_count=row_count,
        adapter_mode="scheduled_signal_series",
    )

    plans: list[SignalPlan] = []
    in_long = False
    for bar_index in range(row_count):
        bar_features = {
            fid: float(values[bar_index]) for fid, values in feature_matrix.items()
        }
        action, reason = _evaluate_bar_action(proposal, bar_features, is_long=in_long)
        if action is SignalAction.BUY:
            quantity: float | None = sizing.quantity
            in_long = True
        elif action is SignalAction.SELL:
            quantity = None
            in_long = False
        else:
            quantity = None

        if action is SignalAction.HOLD and not include_hold:
            continue

        plans.append(
            SignalPlan(
                bar_index=bar_index,
                timestamp=timestamps.iloc[bar_index].to_pydatetime(),
                symbol=data.snapshot.symbol,
                action=action,
                quantity=quantity,
                reason=reason,
                strategy_id=proposal.strategy_id,
                parameter_provenance=provenance,
            )
        )

    series = SignalSeries(
        symbol=data.snapshot.symbol,
        strategy_id=proposal.strategy_id,
        signals=tuple(plans),
        parameter_provenance=provenance,
        data_sha256=data.snapshot.sha256,
        bar_count=row_count,
    )
    series.validate_against(data)
    return series


class ProposalRuleStrategy:
    """Event-driven Strategy adapter evaluating validated v1 rules on actual position state.

    Unlike precomputed ``ScheduledSignalStrategy`` replay, this adapter reads
    ``context.position_quantity`` directly from the authoritative engine on
    every bar close, so rejected BUY orders never leave the strategy stuck in
    a stale ``long_intent`` state.
    """

    strategy_version = "1.0"

    def __init__(
        self,
        handoff: TrustedProposalHandoff,
        sizing: FixedQuantitySizing,
        *,
        feature_registry: FeatureRegistry | None = None,
    ) -> None:
        self._handoff = verify_handoff(handoff)
        if not isinstance(sizing, FixedQuantitySizing):
            raise ProposalValidationError("sizing must be a FixedQuantitySizing instance")
        self._sizing = sizing
        self._registry = (
            feature_registry if feature_registry is not None else FeatureRegistry()
        )
        self._proposal = validate_proposal(
            self._handoff.proposal, feature_registry=self._registry
        )
        self._last_bar_index = -1

    @property
    def strategy_id(self) -> str:
        return self._proposal.strategy_id

    @property
    def proposal(self) -> ValidatedStrategyProposal:
        return self._proposal

    def validate_data(self, validated: ValidatedMarketData) -> None:
        """Verify dataset symbol is permitted by the proposal instrument_scope."""

        if not isinstance(validated, ValidatedMarketData):
            raise SignalPlanError("validated must be a ValidatedMarketData instance")
        _check_instrument_scope(self._proposal, validated.snapshot.symbol)
        _check_timeframe(self._proposal, validated)

    def get_config(self) -> dict[str, Any]:
        return {
            "wrapper": "ProposalRuleStrategy",
            "adapter": "proposal_adapter.v1",
            "proposal": self._proposal.to_provenance(),
            "handoff": self._handoff.to_provenance(),
            "sizing": self._sizing.to_dict(),
            "signal_semantics": dict(SIGNAL_SEMANTICS),
        }

    def on_start(self) -> None:
        self._last_bar_index = -1

    def on_bar(self, context: StrategyContext):
        if context.bar_index <= self._last_bar_index:
            raise SignalPlanError(
                f"non-increasing bar_index {context.bar_index} after {self._last_bar_index}"
            )
        self._last_bar_index = context.bar_index
        _check_instrument_scope(self._proposal, context.symbol)

        # Read strictly causal close history through the bounded MarketDataView.
        close_values = np.asarray(context.view.history("close"), dtype=float)
        feature_matrix = _compute_feature_matrix(
            self._proposal, close_values, self._registry
        )
        bar_features = {
            fid: float(values[-1]) if values.size else math.nan
            for fid, values in feature_matrix.items()
        }

        is_long = context.position_quantity > 0.0
        action, reason = _evaluate_bar_action(
            self._proposal, bar_features, is_long=is_long
        )
        if action is SignalAction.HOLD:
            return ()

        return (
            Signal(
                symbol=context.symbol,
                action=action,
                timestamp=context.timestamp,
                bar_index=context.bar_index,
                quantity=self._sizing.quantity if action is SignalAction.BUY else None,
                reason=reason,
            ),
        )

    def on_finish(self) -> None:
        return None
