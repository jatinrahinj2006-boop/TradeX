"""Pydantic contracts for the Proposal → Backtest API endpoint."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class HandoffPayload(BaseModel):
    """Explicit readiness/export provenance wrapper around a READY envelope."""

    model_config = ConfigDict(extra="forbid")

    ready_envelope: dict[str, Any] = Field(
        ...,
        description=(
            "Full verified Member 2 Readiness envelope (status, eligible_for_backtesting, "
            "critic_verdict, reasons, missing, proposal). Raw proposal JSON is rejected."
        ),
    )
    source_system: str = Field(..., min_length=1)
    exported_by: str = Field(..., min_length=1)
    exported_at: datetime
    readiness_reference: str | None = None


class FixedSizingPayload(BaseModel):
    """Explicit engine-side fixed-quantity sizing configuration."""

    model_config = ConfigDict(extra="forbid")

    model: Literal["fixed_quantity"] = "fixed_quantity"
    quantity: float = Field(..., gt=0, allow_inf_nan=False)


class OhlcvBarPayload(BaseModel):
    """Single OHLCV market bar."""

    model_config = ConfigDict(extra="forbid")

    timestamp: datetime
    open: float = Field(..., allow_inf_nan=False)
    high: float = Field(..., allow_inf_nan=False)
    low: float = Field(..., allow_inf_nan=False)
    close: float = Field(..., allow_inf_nan=False)
    volume: float = Field(..., allow_inf_nan=False)


class MarketDataPayload(BaseModel):
    """Explicit OHLCV dataset submitted for deterministic backtesting."""

    model_config = ConfigDict(extra="forbid")

    symbol: str = Field(..., min_length=1)
    bars: list[OhlcvBarPayload] = Field(..., min_length=1, max_length=10_000)


class BacktestConfigPayload(BaseModel):
    """Explicit backtest execution and cost assumptions."""

    model_config = ConfigDict(extra="forbid")

    initial_capital: float = Field(default=100_000.0, gt=0, allow_inf_nan=False)
    commission_model: Literal["none", "fixed", "percent"] = "none"
    commission_fixed_amount: float = Field(default=0.0, ge=0, allow_inf_nan=False)
    commission_rate: float = Field(default=0.0, ge=0, allow_inf_nan=False)
    commission_minimum: float = Field(default=0.0, ge=0, allow_inf_nan=False)
    slippage_bps: float = Field(default=0.0, ge=0, allow_inf_nan=False)
    slippage_per_share: float = Field(default=0.0, ge=0, allow_inf_nan=False)
    half_spread_bps: float = Field(default=0.0, ge=0, allow_inf_nan=False)
    periods_per_year: float = Field(default=252.0, gt=0, allow_inf_nan=False)
    risk_free_rate_annual: float = Field(default=0.0, gt=-1.0, allow_inf_nan=False)


class ProposalBacktestRequest(BaseModel):
    """Complete request to run a validated READY proposal through BacktestEngine."""

    model_config = ConfigDict(extra="forbid")

    handoff: HandoffPayload
    sizing: FixedSizingPayload
    market_data: MarketDataPayload
    config: BacktestConfigPayload = Field(default_factory=BacktestConfigPayload)


class RiskGateStatus(BaseModel):
    """Explicit status reporting that the Risk Gate is not yet implemented."""

    status: Literal["not_implemented"] = "not_implemented"
    verdict: None = None
    note: str = "Risk Gate is not implemented in this MVP."


class ProposalBacktestResponse(BaseModel):
    """Serialized BacktestResult together with handoff/adapter provenance."""

    result: dict[str, Any]
    provenance: dict[str, Any]
    risk_gate: RiskGateStatus = Field(default_factory=RiskGateStatus)
    trading_mode: Literal["PAPER"] = "PAPER"
    live_trading_enabled: Literal[False] = False
