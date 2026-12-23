"""Performance metric calculations and diagnostics."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

import numpy as np

from ..config import BacktestConfig
from ..models import EquityPoint, TradeRecord, WarningRecord, serialize

ZERO_VARIANCE_EPSILON = 1e-12


@dataclass(frozen=True)
class PerformanceMetrics:
    """Machine-readable performance summary."""

    total_return: float | None
    annualized_return: float | None
    annualized_volatility: float | None
    sharpe_ratio: float | None
    max_drawdown: float | None
    win_rate: float | None
    profit_factor: float | None
    trade_count: int
    total_fees: float
    total_slippage: float
    periods_per_year: float
    risk_free_rate_annual: float
    return_observations: int

    def to_dict(self) -> dict[str, Any]:
        return serialize(self)


def _warning(code: str, message: str, *, context: Mapping[str, Any] | None = None) -> WarningRecord:
    return WarningRecord(code=code, message=message, context=context or {})


def compute_performance(
    *,
    initial_capital: float,
    final_equity: float,
    equity_curve: Sequence[EquityPoint],
    trades: Sequence[TradeRecord],
    total_fees: float,
    total_slippage: float,
    config: BacktestConfig,
) -> tuple[PerformanceMetrics, tuple[WarningRecord, ...]]:
    """Compute metrics without fabricating values for undefined cases."""

    warnings: list[WarningRecord] = []
    periods_per_year = float(config.periods_per_year)
    risk_free_annual = float(config.risk_free_rate_annual)

    if not equity_curve:
        warnings.append(
            _warning(
                "EMPTY_EQUITY_CURVE",
                "equity curve is empty; performance metrics are undefined",
            )
        )
        return (
            PerformanceMetrics(
                total_return=None,
                annualized_return=None,
                annualized_volatility=None,
                sharpe_ratio=None,
                max_drawdown=None,
                win_rate=None,
                profit_factor=None,
                trade_count=len(trades),
                total_fees=float(total_fees),
                total_slippage=float(total_slippage),
                periods_per_year=periods_per_year,
                risk_free_rate_annual=risk_free_annual,
                return_observations=0,
            ),
            tuple(warnings),
        )

    equity_values = [float(initial_capital)] + [
        float(point.equity) for point in equity_curve
    ]
    total_return: float | None
    if initial_capital > 0:
        total_return = (float(final_equity) / float(initial_capital)) - 1.0
    else:  # pragma: no cover - config validation prevents this
        total_return = None
        warnings.append(_warning("INVALID_INITIAL_CAPITAL", "initial capital must be positive"))

    peak = float(initial_capital)
    max_drawdown: float | None = 0.0
    for equity in equity_values:
        if equity > peak:
            peak = equity
        if peak <= 0:
            max_drawdown = None
            warnings.append(
                _warning(
                    "INVALID_PEAK_EQUITY",
                    "peak equity became non-positive; drawdown is undefined",
                )
            )
            break
        drawdown = equity / peak - 1.0
        if max_drawdown is None or drawdown < max_drawdown:
            max_drawdown = drawdown

    returns: list[float] = []
    for previous, current in zip(equity_values[:-1], equity_values[1:]):
        if previous <= 0:
            warnings.append(
                _warning(
                    "INVALID_EQUITY_FOR_RETURN",
                    "encountered non-positive prior equity; return series is undefined",
                )
            )
            returns = []
            break
        returns.append(current / previous - 1.0)

    return_observations = len(returns)
    annualized_return: float | None = None
    annualized_volatility: float | None = None
    sharpe_ratio: float | None = None

    if return_observations < 2:
        warnings.append(
            _warning(
                "INSUFFICIENT_RETURNS",
                "at least two return observations are required for annualized metrics",
                context={"return_observations": return_observations},
            )
        )
    elif final_equity <= 0:
        warnings.append(
            _warning(
                "INVALID_FINAL_EQUITY",
                "final equity is non-positive; annualized return is undefined",
            )
        )
    else:
        years = return_observations / periods_per_year
        if years <= 0:  # pragma: no cover - guarded by periods validation
            warnings.append(
                _warning("INVALID_TIME_BASIS", "annualization time basis is non-positive")
            )
        else:
            try:
                ratio = float(final_equity) / float(initial_capital)
                if ratio <= 0:
                    raise ValueError("ratio must be positive")
                annualized_return = ratio ** (1.0 / years) - 1.0
            except (OverflowError, ValueError) as exc:
                annualized_return = None
                warnings.append(
                    _warning(
                        "ANNUALIZED_RETURN_UNDEFINED",
                        f"annualized return could not be computed: {exc}",
                    )
                )

        array = np.asarray(returns, dtype=float)
        standard_deviation = float(np.std(array, ddof=1))
        mean_return = float(np.mean(array))
        if (
            not math.isfinite(standard_deviation)
            or standard_deviation <= ZERO_VARIANCE_EPSILON
        ):
            annualized_volatility = None
            sharpe_ratio = None
            warnings.append(
                _warning(
                    "ZERO_RETURN_VARIANCE",
                    "return variance is zero or numerically indistinguishable from zero; "
                    "volatility and Sharpe ratio are undefined",
                )
            )
        else:
            try:
                risk_free_period = (1.0 + risk_free_annual) ** (1.0 / periods_per_year) - 1.0
                annualized_volatility = standard_deviation * math.sqrt(periods_per_year)
                sharpe_ratio = (
                    (mean_return - risk_free_period) / standard_deviation
                ) * math.sqrt(periods_per_year)
            except (OverflowError, ValueError, ZeroDivisionError) as exc:
                annualized_volatility = None
                sharpe_ratio = None
                warnings.append(
                    _warning(
                        "RISK_ADJUSTED_METRICS_UNDEFINED",
                        f"volatility/Sharpe could not be computed: {exc}",
                    )
                )

    trade_count = len(trades)
    win_rate: float | None = None
    profit_factor: float | None = None
    if trade_count == 0:
        warnings.append(
            _warning(
                "NO_TRADES",
                "no closed trades occurred; win rate and profit factor are undefined",
            )
        )
    else:
        net_pnls = np.asarray([trade.net_pnl for trade in trades], dtype=float)
        wins = int(np.sum(net_pnls > 0.0))
        win_rate = float(wins / trade_count)
        gross_profit = float(np.sum(net_pnls[net_pnls > 0.0]))
        gross_loss = float(abs(np.sum(net_pnls[net_pnls < 0.0])))
        if gross_loss <= ZERO_VARIANCE_EPSILON:
            profit_factor = None
            warnings.append(
                _warning(
                    "PROFIT_FACTOR_UNDEFINED",
                    "no losing closed trades; profit factor is undefined",
                    context={"gross_profit": gross_profit, "gross_loss": gross_loss},
                )
            )
        else:
            profit_factor = gross_profit / gross_loss

    metrics = PerformanceMetrics(
        total_return=total_return,
        annualized_return=annualized_return,
        annualized_volatility=annualized_volatility,
        sharpe_ratio=sharpe_ratio,
        max_drawdown=max_drawdown,
        win_rate=win_rate,
        profit_factor=profit_factor,
        trade_count=trade_count,
        total_fees=float(total_fees),
        total_slippage=float(total_slippage),
        periods_per_year=periods_per_year,
        risk_free_rate_annual=risk_free_annual,
        return_observations=return_observations,
    )
    return metrics, tuple(warnings)
