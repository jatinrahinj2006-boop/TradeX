"""API endpoint for running a READY StrategyProposal through BacktestEngine."""

from __future__ import annotations

import pandas as pd
from fastapi import APIRouter, HTTPException

from app.schemas.backtesting import (
    ProposalBacktestRequest,
    ProposalBacktestResponse,
)
from backtesting import (
    BacktestConfig,
    CommissionConfig,
    SlippageConfig,
    SpreadConfig,
    run_backtest,
)
from backtesting.data.validator import validate_market_data
from backtesting.exceptions import BacktestError
from proposal_adapter import (
    FixedQuantitySizing,
    ProposalRuleStrategy,
    TrustedProposalHandoff,
    UntrustedHandoffError,
)
from proposal_adapter.adapter import SIGNAL_SEMANTICS

router = APIRouter(prefix="/api/v1/backtests", tags=["Backtesting"])


def _build_market_dataframe(request: ProposalBacktestRequest) -> pd.DataFrame:
    rows = [
        {
            "timestamp": bar.timestamp,
            "open": bar.open,
            "high": bar.high,
            "low": bar.low,
            "close": bar.close,
            "volume": bar.volume,
        }
        for bar in request.market_data.bars
    ]
    frame = pd.DataFrame(rows)
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True)
    return frame


def _build_backtest_config(request: ProposalBacktestRequest) -> BacktestConfig:
    cfg = request.config
    return BacktestConfig(
        initial_capital=cfg.initial_capital,
        commission=CommissionConfig(
            model=cfg.commission_model,
            fixed_amount=cfg.commission_fixed_amount,
            rate=cfg.commission_rate,
            minimum=cfg.commission_minimum,
        ),
        slippage=SlippageConfig(
            bps=cfg.slippage_bps,
            per_share=cfg.slippage_per_share,
        ),
        spread=SpreadConfig(half_spread_bps=cfg.half_spread_bps),
        periods_per_year=cfg.periods_per_year,
        risk_free_rate_annual=cfg.risk_free_rate_annual,
    )


@router.post("/run-proposal", response_model=ProposalBacktestResponse)
def run_proposal_backtest(request: ProposalBacktestRequest) -> ProposalBacktestResponse:
    """Validate a READY proposal handoff and execute it with the authoritative engine.

    Natural-language ``risk_controls`` and ``position_sizing_assumptions`` in the
    proposal are treated strictly as descriptive metadata and are never executed.
    """
    symbol = request.market_data.symbol.strip()
    if not symbol:
        raise HTTPException(status_code=422, detail="market_data.symbol must be non-empty")

    try:
        handoff = TrustedProposalHandoff.from_ready_envelope(
            request.handoff.ready_envelope,
            source_system=request.handoff.source_system,
            exported_by=request.handoff.exported_by,
            exported_at=request.handoff.exported_at,
            readiness_reference=request.handoff.readiness_reference,
        )
    except UntrustedHandoffError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None

    try:
        sizing = FixedQuantitySizing(quantity=request.sizing.quantity)
        strategy = ProposalRuleStrategy(handoff, sizing)
        config = _build_backtest_config(request)
        frame = _build_market_dataframe(request)
        validated_data = validate_market_data(
            frame,
            symbol=symbol,
            gap_policy=config.gap_policy,
            gap_factor=config.gap_factor,
            calendar=config.market_calendar,
            timestamp_unit=config.timestamp_unit,
        )
        strategy.validate_data(validated_data)
        bt_result = run_backtest(frame, strategy, config, symbol=symbol)
    except UntrustedHandoffError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from None
    except BacktestError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None

    return ProposalBacktestResponse(
        result=bt_result.to_dict(),
        provenance={
            "adapter": "proposal_adapter.v1",
            "adapter_mode": "event_driven_proposal_rule_strategy",
            "handoff": handoff.to_provenance(),
            "proposal": strategy.proposal.to_provenance(),
            "sizing": sizing.to_dict(),
            "signal_semantics": dict(SIGNAL_SEMANTICS),
            "data_sha256": validated_data.snapshot.sha256,
            "bar_count": len(validated_data.frame),
        },
    )
