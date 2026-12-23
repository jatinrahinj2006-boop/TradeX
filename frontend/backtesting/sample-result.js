/* Generated from examples.backtesting.run_sma_crossover. Do not edit by hand. */
window.TRADEX_SAMPLE_RESULT = {
  "assumptions": {
    "annualization_convention": "volatility/sharpe use sqrt(periods_per_year); CAGR time basis is return_observations / periods_per_year; periods_per_year must match the market calendar (for example 252 or 365 for daily stock sessions vs 24/7 crypto, 52 for weekly bars, 98280-525600 for minute bars depending on session convention)",
    "bar_frequency": null,
    "bar_timestamp_convention": "source_timestamp; eligibility enforced by bar_index",
    "cash_tolerance": 1e-09,
    "commission": {
      "fixed_amount": 1.0,
      "minimum": 0.0,
      "model": "fixed",
      "rate": 0.0
    },
    "data_end": "2024-01-10T00:00:00+00:00",
    "data_rows": 10,
    "data_sha256": "adda70dc88a45b11e6203acfb42508e2a228e7adcd27f39853cc83011588a0cb",
    "data_start": "2024-01-01T00:00:00+00:00",
    "engine_version": "0.2.0",
    "execution_model": "next_bar_open_market",
    "gap_factor": 2.0,
    "gap_policy": "warn",
    "intrabar_paths": false,
    "long_only": true,
    "market_calendar": "continuous",
    "max_drawdown_sign": "negative_decimal",
    "max_open_orders_per_symbol": 1,
    "order_types": [
      "market"
    ],
    "partial_fills": false,
    "periods_per_year": 252.0,
    "quantity_tolerance": 1e-09,
    "realized_pnl_convention": "gross P&L uses execution prices (slippage/spread embedded); net P&L subtracts commissions only",
    "realized_pnl_definition": "closed-trade P&L; gross uses execution prices, net subtracts allocated commissions",
    "risk_free_rate_annual": 0.0,
    "risk_free_rate_convention": "(1 + annual_rate) ** (1 / periods_per_year) - 1",
    "short_selling": false,
    "slippage": {
      "bps": 0.0,
      "per_share": 0.05
    },
    "spread": {
      "half_spread_bps": 0.0
    },
    "strategy_class": "backtesting.strategy.sma_crossover.SmaCrossoverStrategy",
    "strategy_config": {
      "fast_window": 2,
      "slow_window": 3,
      "trade_size": 10.0
    },
    "strategy_id": "sma_crossover",
    "strategy_version": "1.0",
    "symbol": "SYNTHETIC",
    "timestamp_precision": "microsecond_utc",
    "timestamp_unit": null,
    "total_costs_definition": "total_fees + total_slippage; slippage/spread is embedded in execution prices and is not deducted a second time",
    "total_pnl_definition": "final_equity - initial_capital (includes unrealized positions and fees)",
    "total_slippage_definition": "sum(quantity * abs(execution_price - reference_open_price)); includes configured slippage and half-spread",
    "validator_version": "1.0"
  },
  "data_snapshot": {
    "bar_interval_seconds": 86400.0,
    "columns": [
      "timestamp",
      "open",
      "high",
      "low",
      "close",
      "volume"
    ],
    "end_timestamp": "2024-01-10T00:00:00+00:00",
    "gaps": [],
    "row_count": 10,
    "sha256": "adda70dc88a45b11e6203acfb42508e2a228e7adcd27f39853cc83011588a0cb",
    "start_timestamp": "2024-01-01T00:00:00+00:00",
    "symbol": "SYNTHETIC",
    "timezone": "UTC",
    "validator_version": "1.0"
  },
  "equity_curve": [
    {
      "bar_index": 0,
      "cash": 10000.0,
      "drawdown": 0.0,
      "equity": 10000.0,
      "market_value": 0.0,
      "peak_equity": 10000.0,
      "timestamp": "2024-01-01T00:00:00+00:00"
    },
    {
      "bar_index": 1,
      "cash": 10000.0,
      "drawdown": 0.0,
      "equity": 10000.0,
      "market_value": 0.0,
      "peak_equity": 10000.0,
      "timestamp": "2024-01-02T00:00:00+00:00"
    },
    {
      "bar_index": 2,
      "cash": 10000.0,
      "drawdown": 0.0,
      "equity": 10000.0,
      "market_value": 0.0,
      "peak_equity": 10000.0,
      "timestamp": "2024-01-03T00:00:00+00:00"
    },
    {
      "bar_index": 3,
      "cash": 10000.0,
      "drawdown": 0.0,
      "equity": 10000.0,
      "market_value": 0.0,
      "peak_equity": 10000.0,
      "timestamp": "2024-01-04T00:00:00+00:00"
    },
    {
      "bar_index": 4,
      "cash": 10000.0,
      "drawdown": 0.0,
      "equity": 10000.0,
      "market_value": 0.0,
      "peak_equity": 10000.0,
      "timestamp": "2024-01-05T00:00:00+00:00"
    },
    {
      "bar_index": 5,
      "cash": 10000.0,
      "drawdown": 0.0,
      "equity": 10000.0,
      "market_value": 0.0,
      "peak_equity": 10000.0,
      "timestamp": "2024-01-06T00:00:00+00:00"
    },
    {
      "bar_index": 6,
      "cash": 9888.5,
      "drawdown": 0.0,
      "equity": 10008.5,
      "market_value": 120.0,
      "peak_equity": 10008.5,
      "timestamp": "2024-01-07T00:00:00+00:00"
    },
    {
      "bar_index": 7,
      "cash": 9888.5,
      "drawdown": 0.0,
      "equity": 10018.5,
      "market_value": 130.0,
      "peak_equity": 10018.5,
      "timestamp": "2024-01-08T00:00:00+00:00"
    },
    {
      "bar_index": 8,
      "cash": 9888.5,
      "drawdown": -0.0029944602485402205,
      "equity": 9988.5,
      "market_value": 100.0,
      "peak_equity": 10018.5,
      "timestamp": "2024-01-09T00:00:00+00:00"
    },
    {
      "bar_index": 9,
      "cash": 9987.0,
      "drawdown": -0.003144183260967215,
      "equity": 9987.0,
      "market_value": 0.0,
      "peak_equity": 10018.5,
      "timestamp": "2024-01-10T00:00:00+00:00"
    }
  ],
  "executions": [
    {
      "bar_index": 6,
      "commission": 1.0,
      "execution_id": "EXEC-000001",
      "execution_price": 11.05,
      "notional": 110.5,
      "order_id": "ORD-000001",
      "quantity": 10.0,
      "reference_price": 11.0,
      "side": "buy",
      "slippage_cost": 0.5000000000000071,
      "slippage_per_share": 0.05000000000000071,
      "symbol": "SYNTHETIC",
      "timestamp": "2024-01-07T00:00:00+00:00"
    },
    {
      "bar_index": 9,
      "commission": 1.0,
      "execution_id": "EXEC-000002",
      "execution_price": 9.95,
      "notional": 99.5,
      "order_id": "ORD-000002",
      "quantity": 10.0,
      "reference_price": 10.0,
      "side": "sell",
      "slippage_cost": 0.5000000000000071,
      "slippage_per_share": 0.05000000000000071,
      "symbol": "SYNTHETIC",
      "timestamp": "2024-01-10T00:00:00+00:00"
    }
  ],
  "final_equity": 9987.0,
  "initial_capital": 10000.0,
  "metrics": {
    "annualized_return": -0.032249828658329704,
    "annualized_volatility": 0.017180946580978376,
    "max_drawdown": -0.003144183260967215,
    "periods_per_year": 252.0,
    "profit_factor": 0.0,
    "return_observations": 10,
    "risk_free_rate_annual": 0.0,
    "sharpe_ratio": -1.9001369873661533,
    "total_fees": 2.0,
    "total_return": -0.0012999999999999678,
    "total_slippage": 1.0000000000000142,
    "trade_count": 1,
    "win_rate": 0.0
  },
  "open_positions": [],
  "orders": [
    {
      "average_fill_price": 11.05,
      "created_at": "2024-01-06T00:00:00+00:00",
      "eligible_bar_index": 6,
      "execution_id": "EXEC-000001",
      "filled_quantity": 10.0,
      "order_id": "ORD-000001",
      "order_type": "market",
      "quantity": 10.0,
      "rejection_reason": null,
      "side": "buy",
      "signal_bar_index": 5,
      "signal_reason": "fast_sma_crossed_above_slow_sma:10>9",
      "status": "filled",
      "submitted_at": "2024-01-06T00:00:00+00:00",
      "symbol": "SYNTHETIC"
    },
    {
      "average_fill_price": 9.95,
      "created_at": "2024-01-09T00:00:00+00:00",
      "eligible_bar_index": 9,
      "execution_id": "EXEC-000002",
      "filled_quantity": 10.0,
      "order_id": "ORD-000002",
      "order_type": "market",
      "quantity": 10.0,
      "rejection_reason": null,
      "side": "sell",
      "signal_bar_index": 8,
      "signal_reason": "fast_sma_crossed_below_slow_sma:11.5<11.6666666667",
      "status": "filled",
      "submitted_at": "2024-01-09T00:00:00+00:00",
      "symbol": "SYNTHETIC"
    }
  ],
  "realized_pnl_gross": -11.000000000000014,
  "realized_pnl_net": -13.000000000000014,
  "run_id": "bt-758bfaa52018748b",
  "status": "completed",
  "strategy_id": "sma_crossover",
  "total_costs": 3.000000000000014,
  "total_fees": 2.0,
  "total_pnl": -13.0,
  "total_return": -0.0012999999999999678,
  "total_slippage": 1.0000000000000142,
  "trades": [
    {
      "direction": "long",
      "entry_bar_index": 6,
      "entry_commission": 1.0,
      "entry_price": 11.05,
      "entry_timestamp": "2024-01-07T00:00:00+00:00",
      "exit_bar_index": 9,
      "exit_commission": 1.0,
      "exit_price": 9.95,
      "exit_timestamp": "2024-01-10T00:00:00+00:00",
      "gross_pnl": -11.000000000000014,
      "net_pnl": -13.000000000000014,
      "quantity": 10.0,
      "slippage_cost": 1.0000000000000142,
      "symbol": "SYNTHETIC",
      "total_commissions": 2.0,
      "trade_id": "TRD-000001"
    }
  ],
  "warnings": []
};
