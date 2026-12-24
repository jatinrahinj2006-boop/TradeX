from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import pytest

from backtesting.config import BacktestConfig
from backtesting.models import EquityPoint, TradeRecord
from backtesting.performance import compute_performance

START = datetime(2024, 1, 1, tzinfo=timezone.utc)


def _curve(equities, initial_capital=100.0):
    points = []
    peak = initial_capital
    for index, equity in enumerate(equities):
        peak = max(peak, equity)
        points.append(
            EquityPoint(
                timestamp=START + timedelta(days=index),
                bar_index=index,
                cash=equity,
                market_value=0.0,
                equity=equity,
                peak_equity=peak,
                drawdown=equity / peak - 1.0,
            )
        )
    return points


def _trade(net_pnl):
    return TradeRecord(
        trade_id="TRD-000001",
        symbol="TEST",
        direction="long",
        entry_timestamp=START,
        entry_bar_index=0,
        exit_timestamp=START + timedelta(days=1),
        exit_bar_index=1,
        quantity=1.0,
        entry_price=100.0,
        exit_price=100.0 + net_pnl,
        gross_pnl=net_pnl,
        entry_commission=0.0,
        exit_commission=0.0,
        total_commissions=0.0,
        slippage_cost=0.0,
        net_pnl=net_pnl,
    )


def test_return_volatility_sharpe_cagr_formulas():
    config = BacktestConfig(
        initial_capital=100.0,
        periods_per_year=2.0,
        risk_free_rate_annual=0.0,
    )
    # Returns: 10%, 20% over two periods -> years = 2/2 = 1.
    metrics, warnings = compute_performance(
        initial_capital=100.0,
        final_equity=132.0,
        equity_curve=_curve([110.0, 132.0]),
        trades=[_trade(10.0), _trade(-5.0), _trade(20.0)],
        total_fees=7.0,
        total_slippage=3.0,
        config=config,
    )
    assert metrics.total_return == pytest.approx(0.32)
    assert metrics.annualized_return == pytest.approx(0.32)
    assert metrics.annualized_volatility == pytest.approx(0.10)
    # mean excess = 0.15, sample std = sqrt(0.005), sqrt(periods) = sqrt(2)
    assert metrics.sharpe_ratio == pytest.approx(3.0)
    assert metrics.max_drawdown == pytest.approx(0.0)
    assert metrics.win_rate == pytest.approx(2 / 3)
    assert metrics.profit_factor == pytest.approx(30.0 / 5.0)
    assert metrics.trade_count == 3
    assert metrics.total_fees == 7.0
    assert metrics.total_slippage == 3.0
    assert metrics.return_observations == 2
    assert not any(w.code in {"INSUFFICIENT_RETURNS", "ZERO_RETURN_VARIANCE"} for w in warnings)


def test_sharpe_uses_consistent_period_risk_free_rate():
    config = BacktestConfig(
        initial_capital=100.0,
        periods_per_year=2.0,
        risk_free_rate_annual=0.21,
    )
    metrics, _ = compute_performance(
        initial_capital=100.0,
        final_equity=132.0,
        equity_curve=_curve([110.0, 132.0]),
        trades=[_trade(10.0)],
        total_fees=0.0,
        total_slippage=0.0,
        config=config,
    )
    # rf_period = sqrt(1.21) - 1 = 0.10; mean return = 0.15
    assert metrics.sharpe_ratio == pytest.approx(1.0)


def test_max_drawdown_is_negative_decimal_with_initial_peak():
    config = BacktestConfig(initial_capital=100.0, periods_per_year=3.0)
    metrics, _ = compute_performance(
        initial_capital=100.0,
        final_equity=110.0,
        equity_curve=_curve([120.0, 90.0, 110.0]),
        trades=[_trade(10.0)],
        total_fees=0.0,
        total_slippage=0.0,
        config=config,
    )
    assert metrics.max_drawdown == pytest.approx(-0.25)
    assert metrics.total_return == pytest.approx(0.10)


def test_zero_variance_and_insufficient_returns_are_none_with_warnings():
    config = BacktestConfig(initial_capital=100.0, periods_per_year=252.0)
    zero_metrics, zero_warnings = compute_performance(
        initial_capital=100.0,
        final_equity=100.0,
        equity_curve=_curve([100.0, 100.0]),
        trades=[],
        total_fees=0.0,
        total_slippage=0.0,
        config=config,
    )
    assert zero_metrics.annualized_volatility is None
    assert zero_metrics.sharpe_ratio is None
    assert zero_metrics.win_rate is None
    assert zero_metrics.profit_factor is None
    assert {w.code for w in zero_warnings} >= {
        "ZERO_RETURN_VARIANCE",
        "NO_TRADES",
    }

    short_metrics, short_warnings = compute_performance(
        initial_capital=100.0,
        final_equity=101.0,
        equity_curve=_curve([101.0]),
        trades=[_trade(1.0)],
        total_fees=0.0,
        total_slippage=0.0,
        config=config,
    )
    assert short_metrics.annualized_return is None
    assert short_metrics.annualized_volatility is None
    assert short_metrics.sharpe_ratio is None
    assert any(w.code == "INSUFFICIENT_RETURNS" for w in short_warnings)


def test_profit_factor_undefined_without_losing_trades():
    config = BacktestConfig(initial_capital=100.0, periods_per_year=2.0)
    metrics, warnings = compute_performance(
        initial_capital=100.0,
        final_equity=110.0,
        equity_curve=_curve([105.0, 110.0]),
        trades=[_trade(5.0), _trade(5.0)],
        total_fees=0.0,
        total_slippage=0.0,
        config=config,
    )
    assert metrics.win_rate == pytest.approx(1.0)
    assert metrics.profit_factor is None
    assert any(w.code == "PROFIT_FACTOR_UNDEFINED" for w in warnings)


def test_profit_factor_zero_when_no_winning_trades():
    config = BacktestConfig(initial_capital=100.0, periods_per_year=2.0)
    metrics, _ = compute_performance(
        initial_capital=100.0,
        final_equity=95.0,
        equity_curve=_curve([97.0, 95.0]),
        trades=[_trade(-5.0)],
        total_fees=0.0,
        total_slippage=0.0,
        config=config,
    )
    assert metrics.win_rate == 0.0
    assert metrics.profit_factor == 0.0


def test_empty_equity_curve_returns_undefined_metrics():
    config = BacktestConfig(initial_capital=100.0)
    metrics, warnings = compute_performance(
        initial_capital=100.0,
        final_equity=100.0,
        equity_curve=[],
        trades=[],
        total_fees=0.0,
        total_slippage=0.0,
        config=config,
    )
    assert metrics.total_return is None
    assert metrics.max_drawdown is None
    assert any(w.code == "EMPTY_EQUITY_CURVE" for w in warnings)
