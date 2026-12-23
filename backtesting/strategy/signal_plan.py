"""Immutable precomputed signal plans and series for scheduled replay.

These contracts bridge vectorized research signal generation and the
authoritative event-driven backtesting engine. A signal at bar ``i`` is an
intent evaluated at that bar's close; orders remain eligible no earlier than
bar ``i + 1`` because the existing OMS/engine enforces that boundary.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterator, Mapping, TYPE_CHECKING

from ..exceptions import SignalPlanError
from ..models import SignalAction, freeze_value, serialize

if TYPE_CHECKING:  # pragma: no cover
    from ..data.validator import ValidatedMarketData


def _validate_parameter_provenance(value: Any, *, context: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise SignalPlanError(f"{context} parameter_provenance must be a mapping")
    frozen = freeze_value(value)
    return frozen


@dataclass(frozen=True)
class SignalPlan:
    """One immutable scheduled signal intent at a specific dataset bar."""

    bar_index: int
    timestamp: datetime
    symbol: str
    action: SignalAction
    quantity: float | None = None
    reason: str = ""
    strategy_id: str = ""
    parameter_provenance: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if (
            not isinstance(self.bar_index, int)
            or isinstance(self.bar_index, bool)
            or self.bar_index < 0
        ):
            raise SignalPlanError("bar_index must be a non-negative integer")
        if not isinstance(self.timestamp, datetime) or self.timestamp.tzinfo is None:
            raise SignalPlanError("timestamp must be a timezone-aware datetime")
        if not isinstance(self.symbol, str) or not self.symbol.strip():
            raise SignalPlanError("symbol must be a non-empty string")
        if not isinstance(self.strategy_id, str) or not self.strategy_id.strip():
            raise SignalPlanError("strategy_id must be a non-empty string")
        action = self.action
        if isinstance(action, str):
            try:
                action = SignalAction(action.strip().lower())
            except ValueError as exc:
                raise SignalPlanError(f"invalid signal action: {self.action!r}") from exc
            object.__setattr__(self, "action", action)
        elif not isinstance(action, SignalAction):
            raise SignalPlanError(f"invalid signal action: {self.action!r}")

        if self.quantity is not None:
            if isinstance(self.quantity, bool) or not isinstance(self.quantity, (int, float)):
                raise SignalPlanError("quantity must be a finite positive number or None")
            quantity = float(self.quantity)
            if not math.isfinite(quantity) or quantity <= 0:
                raise SignalPlanError("quantity must be a finite positive number or None")
            object.__setattr__(self, "quantity", quantity)
        if action is SignalAction.BUY and self.quantity is None:
            raise SignalPlanError("BUY plan requires a positive quantity")
        if action is SignalAction.HOLD and self.quantity is not None:
            raise SignalPlanError("HOLD plan must not specify a quantity")
        if not isinstance(self.reason, str):
            raise SignalPlanError("reason must be a string")
        object.__setattr__(
            self,
            "parameter_provenance",
            _validate_parameter_provenance(
                self.parameter_provenance, context="SignalPlan"
            ),
        )

    @property
    def parameters(self) -> Mapping[str, Any]:
        """Ergonomic alias for parameter provenance."""

        return self.parameter_provenance

    def to_dict(self) -> dict[str, Any]:
        return serialize(self)


@dataclass(frozen=True)
class SignalSeries:
    """Immutable ordered series of scheduled signals with provenance."""

    symbol: str
    strategy_id: str
    signals: tuple[SignalPlan, ...] = ()
    parameter_provenance: Mapping[str, Any] = field(default_factory=dict)
    data_sha256: str | None = None
    bar_count: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.symbol, str) or not self.symbol.strip():
            raise SignalPlanError("symbol must be a non-empty string")
        if not isinstance(self.strategy_id, str) or not self.strategy_id.strip():
            raise SignalPlanError("strategy_id must be a non-empty string")
        if isinstance(self.signals, (list, tuple)):
            signals_tuple = tuple(self.signals)
        else:
            raise SignalPlanError("signals must be a sequence of SignalPlan objects")
        previous_index = -1
        previous_timestamp: datetime | None = None
        for position, plan in enumerate(signals_tuple):
            if not isinstance(plan, SignalPlan):
                raise SignalPlanError(
                    f"signals[{position}] must be a SignalPlan, got {type(plan)!r}"
                )
            if plan.symbol != self.symbol:
                raise SignalPlanError(
                    f"signals[{position}] symbol {plan.symbol!r} does not match "
                    f"series symbol {self.symbol!r}"
                )
            if plan.strategy_id != self.strategy_id:
                raise SignalPlanError(
                    f"signals[{position}] strategy_id {plan.strategy_id!r} does not "
                    f"match series strategy_id {self.strategy_id!r}"
                )
            if plan.bar_index <= previous_index:
                raise SignalPlanError(
                    "signal bar_index values must be strictly increasing and unique"
                )
            if previous_timestamp is not None and plan.timestamp <= previous_timestamp:
                raise SignalPlanError(
                    "signal timestamps must be strictly increasing"
                )
            previous_index = plan.bar_index
            previous_timestamp = plan.timestamp
        object.__setattr__(self, "signals", signals_tuple)
        object.__setattr__(
            self,
            "parameter_provenance",
            _validate_parameter_provenance(
                self.parameter_provenance, context="SignalSeries"
            ),
        )
        if self.data_sha256 is not None and (
            not isinstance(self.data_sha256, str) or not self.data_sha256
        ):
            raise SignalPlanError("data_sha256 must be a non-empty string or None")
        if self.bar_count is not None and (
            not isinstance(self.bar_count, int)
            or isinstance(self.bar_count, bool)
            or self.bar_count < 0
        ):
            raise SignalPlanError("bar_count must be a non-negative integer or None")
        if self.bar_count is not None and signals_tuple:
            if signals_tuple[-1].bar_index >= self.bar_count:
                raise SignalPlanError(
                    f"signal bar_index {signals_tuple[-1].bar_index} is outside "
                    f"dataset bar_count {self.bar_count}"
                )

    @property
    def parameters(self) -> Mapping[str, Any]:
        """Ergonomic alias for parameter provenance."""

        return self.parameter_provenance

    def __len__(self) -> int:
        return len(self.signals)

    def __iter__(self) -> Iterator[SignalPlan]:
        return iter(self.signals)

    def validate_against(self, data: "ValidatedMarketData") -> None:
        """Validate exact symbol, bar-index, timestamp, and provenance alignment.

        Raises :class:`SignalPlanError` on any mismatch. The check is exact:
        every scheduled timestamp must equal the canonical UTC timestamp of
        the corresponding dataset bar and the series-level data hash/bar count
        (when recorded) must match the validated snapshot.
        """

        snapshot = getattr(data, "snapshot", None)
        frame = getattr(data, "frame", None)
        if snapshot is None or frame is None:
            raise SignalPlanError(
                "dataset alignment requires a ValidatedMarketData-like object"
            )
        if snapshot.symbol != self.symbol:
            raise SignalPlanError(
                f"signal series symbol {self.symbol!r} does not match dataset "
                f"symbol {snapshot.symbol!r}"
            )
        if self.bar_count is not None and snapshot.row_count != self.bar_count:
            raise SignalPlanError(
                f"signal series bar_count {self.bar_count} does not match dataset "
                f"row_count {snapshot.row_count}"
            )
        if self.data_sha256 is not None and snapshot.sha256 != self.data_sha256:
            raise SignalPlanError(
                "signal series data_sha256 does not match validated dataset hash"
            )
        timestamps = frame["timestamp"]
        row_count = len(frame)
        for position, plan in enumerate(self.signals):
            if plan.symbol != snapshot.symbol:
                raise SignalPlanError(
                    f"signal {position} symbol {plan.symbol!r} does not match "
                    f"dataset symbol {snapshot.symbol!r}"
                )
            if plan.bar_index >= row_count:
                raise SignalPlanError(
                    f"signal {position} bar_index {plan.bar_index} is outside dataset "
                    f"rows 0..{row_count - 1}"
                )
            expected_timestamp = timestamps.iloc[plan.bar_index].to_pydatetime()
            if plan.timestamp != expected_timestamp:
                raise SignalPlanError(
                    f"signal {position} timestamp {plan.timestamp.isoformat()} does not "
                    f"match dataset bar {plan.bar_index} timestamp "
                    f"{expected_timestamp.isoformat()}"
                )

    def to_dict(self) -> dict[str, Any]:
        return serialize(self)
