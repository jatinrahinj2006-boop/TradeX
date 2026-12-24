"""Chronological event-driven backtesting engine."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Sequence

import pandas as pd

from .config import BacktestConfig, validate_annualization_frequency
from .data.feed import MarketDataFeed
from .data.validator import VALIDATOR_VERSION, ValidatedMarketData, validate_market_data
from .exceptions import DataValidationError, StrategyError
from .execution.simulator import ExecutionSimulator
from .models import (
    BacktestStatus,
    EquityPoint,
    ExecutionRecord,
    GapPolicy,
    Signal,
    SignalAction,
    WarningRecord,
    serialize,
)
from .orders.manager import OrderManager
from .performance.metrics import compute_performance
from .portfolio.accounting import PortfolioAccounting
from .result import BacktestResult
from .strategy.base import Strategy, StrategyContext

ENGINE_VERSION = "0.2.0"


def _safe_strategy_config(strategy: Strategy) -> Any:
    """Capture deterministic, JSON-safe strategy configuration provenance."""

    config_value = getattr(strategy, "config", None)
    if config_value is not None:
        return serialize(config_value)
    get_config = getattr(strategy, "get_config", None)
    if callable(get_config):
        return serialize(get_config())
    # Explicit fallback for simple custom strategies without a .config object:
    # capture public non-callable instance parameters only. Runtime/private
    # state is intentionally excluded so repeated runs remain deterministic.
    captured: dict[str, Any] = {}
    for name, value in vars(strategy).items():
        if name.startswith("_") or callable(value):
            continue
        serialized = serialize(value)
        try:
            json.dumps(serialized, sort_keys=True, allow_nan=False)
        except (TypeError, ValueError):
            continue
        captured[name] = serialized
    return captured or None


def _strategy_version(strategy: Strategy) -> Any:
    version = getattr(strategy, "strategy_version", None)
    if version is None:
        return None
    if isinstance(version, (str, int, float)) and not isinstance(version, bool):
        return version
    return serialize(version)


def _deterministic_run_id(
    *,
    symbol: str,
    strategy_id: str,
    strategy_version: Any,
    strategy_class: str,
    strategy_config: Any,
    config: BacktestConfig,
    data_sha256: str,
) -> str:
    payload = {
        "engine_version": ENGINE_VERSION,
        "validator_version": VALIDATOR_VERSION,
        "symbol": symbol,
        "strategy_id": strategy_id,
        "strategy_version": strategy_version,
        "strategy_class": strategy_class,
        "strategy_config": serialize(strategy_config),
        "config": serialize(config),
        "data_sha256": data_sha256,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return f"bt-{hashlib.sha256(encoded).hexdigest()[:16]}"


class BacktestEngine:
    """Run one deterministic backtest over validated, chronological OHLCV data."""

    def run(
        self,
        data: pd.DataFrame,
        strategy: Strategy,
        config: BacktestConfig,
        *,
        symbol: str = "ASSET",
        run_id: str | None = None,
    ) -> BacktestResult:
        """Execute a strategy against historical data and return a result contract.

        Signal generation occurs at each bar close using data available through
        that bar. Orders become eligible at the next bar's open, where they are
        simulated, accounted for, and recorded.
        """

        if not isinstance(config, BacktestConfig):
            raise TypeError("config must be a BacktestConfig")
        if not isinstance(strategy, Strategy):
            raise StrategyError("strategy does not implement the TradeStrategy protocol")
        strategy_id = getattr(strategy, "strategy_id", "")
        if not isinstance(strategy_id, str) or not strategy_id.strip():
            raise StrategyError("strategy_id must be a non-empty string")

        validated = validate_market_data(
            data,
            symbol,
            gap_policy=config.gap_policy,
            gap_factor=config.gap_factor,
            calendar=config.market_calendar,
            timestamp_unit=config.timestamp_unit,
        )
        return self._run_validated(validated, strategy, config, run_id=run_id)

    def run_validated(
        self,
        validated: ValidatedMarketData,
        strategy: Strategy,
        config: BacktestConfig,
        *,
        run_id: str | None = None,
    ) -> BacktestResult:
        """Execute a strategy against an already validated dataset.

        This is intended for sweeps that validate a dataset once and reuse it
        across candidates. Each call still constructs a fresh feed, portfolio,
        order manager, execution simulator, and strategy state through its own
        lifecycle callbacks. The validated frame is treated as immutable and
        copied by the feed before use.
        """

        if not isinstance(validated, ValidatedMarketData):
            raise TypeError("validated must be a ValidatedMarketData")
        if not isinstance(config, BacktestConfig):
            raise TypeError("config must be a BacktestConfig")
        if not isinstance(strategy, Strategy):
            raise StrategyError("strategy does not implement the TradeStrategy protocol")
        strategy_id = getattr(strategy, "strategy_id", "")
        if not isinstance(strategy_id, str) or not strategy_id.strip():
            raise StrategyError("strategy_id must be a non-empty string")
        if config.gap_policy is GapPolicy.RAISE and validated.snapshot.gaps:
            raise DataValidationError(
                "validated market data contains gaps and gap_policy is 'raise'"
            )
        return self._run_validated(validated, strategy, config, run_id=run_id)

    def _run_validated(
        self,
        validated: ValidatedMarketData,
        strategy: Strategy,
        config: BacktestConfig,
        *,
        run_id: str | None,
    ) -> BacktestResult:
        strategy_id = getattr(strategy, "strategy_id", "")
        if not isinstance(strategy_id, str) or not strategy_id.strip():
            raise StrategyError("strategy_id must be a non-empty string")
        snapshot = validated.snapshot
        feed = MarketDataFeed(validated)
        portfolio = PortfolioAccounting(
            initial_capital=config.initial_capital,
            cash_tolerance=config.cash_tolerance,
            quantity_tolerance=config.quantity_tolerance,
        )
        order_manager = OrderManager(
            max_open_orders_per_symbol=config.max_open_orders_per_symbol,
            quantity_tolerance=config.quantity_tolerance,
        )
        simulator = ExecutionSimulator.from_config(config)

        warnings: list[WarningRecord] = []
        for code, message in validate_annualization_frequency(
            config, snapshot.bar_interval_seconds
        ):
            warnings.append(WarningRecord(code=code, message=message))
        for gap in snapshot.gaps:
            warnings.append(
                WarningRecord(
                    code="DATA_GAP",
                    message=(
                        "market-data gap detected between "
                        f"{gap.previous_timestamp.isoformat()} and "
                        f"{gap.next_timestamp.isoformat()}; missing bars were not filled"
                    ),
                    timestamp=gap.next_timestamp,
                    context=gap.to_dict(),
                )
            )

        validate_data = getattr(strategy, "validate_data", None)
        if callable(validate_data):
            # Optional strategy hook for exact alignment with validated input,
            # used by ScheduledSignalStrategy before any bar is evaluated.
            validate_data(validated)

        strategy_config = _safe_strategy_config(strategy)
        strategy_version = _strategy_version(strategy)
        strategy_class = f"{type(strategy).__module__}.{type(strategy).__qualname__}"
        resolved_run_id = run_id or _deterministic_run_id(
            symbol=snapshot.symbol,
            strategy_id=strategy_id,
            strategy_version=strategy_version,
            strategy_class=strategy_class,
            strategy_config=strategy_config,
            config=config,
            data_sha256=snapshot.sha256,
        )
        if not isinstance(resolved_run_id, str) or not resolved_run_id.strip():
            raise ValueError("run_id must be a non-empty string when supplied")

        strategy.on_start()
        equity_curve: list[EquityPoint] = []
        executions: list[ExecutionRecord] = []
        peak_equity = float(config.initial_capital)
        last_bar = None

        for bar_index in range(len(feed)):
            bar = feed.get_bar(bar_index)
            last_bar = bar

            # Open phase: pending orders from earlier bars execute at this bar's open.
            for order in order_manager.eligible_pending(bar_index):
                outcome = simulator.simulate(order, bar, portfolio.view())
                if outcome.execution is not None:
                    execution = outcome.execution
                    portfolio.apply_fill(execution)
                    order_manager.mark_filled(order, execution)
                    executions.append(execution)
                else:
                    reason = outcome.rejection_reason or "execution_rejected"
                    order_manager.mark_rejected(order, reason)
                    warnings.append(
                        WarningRecord(
                            code="ORDER_REJECTED",
                            message=(
                                f"order {order.order_id} rejected during execution: {reason}"
                            ),
                            bar_index=bar_index,
                            timestamp=bar.timestamp,
                            context={
                                "order_id": order.order_id,
                                "reason": reason,
                                "side": order.side.value,
                                "quantity": order.quantity,
                            },
                        )
                    )

            # Close phase: update visible history, evaluate strategy, queue next-bar orders.
            visible_view = feed.view_through(bar_index)
            pre_signal_valuation = portfolio.valuation({snapshot.symbol: bar.close})
            context = StrategyContext(
                symbol=snapshot.symbol,
                bar_index=bar_index,
                timestamp=bar.timestamp,
                close=float(bar.close),
                view=visible_view,
                position_quantity=portfolio.quantity(snapshot.symbol),
                cash=portfolio.cash,
                equity=pre_signal_valuation.equity,
            )
            emitted = strategy.on_bar(context)
            if emitted is None:
                signal_sequence: Sequence[Signal] = ()
            elif isinstance(emitted, Signal):
                signal_sequence = (emitted,)
            else:
                try:
                    signal_sequence = tuple(emitted)
                except TypeError as exc:
                    raise StrategyError(
                        f"strategy {strategy_id!r} must return Signal, a sequence of Signal, or None"
                    ) from exc

            for signal in signal_sequence:
                if not isinstance(signal, Signal):
                    raise StrategyError(
                        f"strategy {strategy_id!r} emitted a non-Signal object: {type(signal)!r}"
                    )
                if not isinstance(signal.action, SignalAction):
                    raise StrategyError(
                        f"strategy emitted invalid signal action: {signal.action!r}"
                    )
                if signal.symbol != snapshot.symbol:
                    raise StrategyError(
                        f"strategy emitted signal for symbol {signal.symbol!r}, "
                        f"expected {snapshot.symbol!r}"
                    )
                if signal.bar_index != bar_index:
                    raise StrategyError(
                        f"strategy emitted signal for bar {signal.bar_index}, "
                        f"current bar is {bar_index}"
                    )
                if signal.timestamp != bar.timestamp:
                    raise StrategyError(
                        f"strategy emitted signal timestamp {signal.timestamp!r}, "
                        f"expected {bar.timestamp!r}"
                    )
                order = order_manager.submit_signal(
                    signal,
                    current_bar_index=bar_index,
                    timestamp=bar.timestamp,
                    portfolio_view=portfolio.view(),
                    symbol=snapshot.symbol,
                )
                if order is not None and order.rejection_reason is not None:
                    warnings.append(
                        WarningRecord(
                            code="ORDER_REJECTED",
                            message=(
                                f"order {order.order_id} rejected: {order.rejection_reason}"
                            ),
                            bar_index=bar_index,
                            timestamp=bar.timestamp,
                            context={
                                "order_id": order.order_id,
                                "reason": order.rejection_reason,
                                "side": order.side.value,
                                "quantity": order.quantity,
                            },
                        )
                    )

            # Mark to close and record the bar-close equity point.
            valuation = portfolio.valuation({snapshot.symbol: bar.close})
            peak_equity = max(peak_equity, valuation.equity)
            drawdown = valuation.equity / peak_equity - 1.0 if peak_equity > 0 else 0.0
            equity_curve.append(
                EquityPoint(
                    timestamp=bar.timestamp,
                    bar_index=bar_index,
                    cash=valuation.cash,
                    market_value=valuation.market_value,
                    equity=valuation.equity,
                    peak_equity=peak_equity,
                    drawdown=drawdown,
                )
            )

        strategy.on_finish()

        expired = order_manager.expire_pending()
        if expired:
            warnings.append(
                WarningRecord(
                    code="PENDING_ORDERS_EXPIRED",
                    message=(
                        f"{len(expired)} pending order(s) expired at end of data without execution"
                    ),
                    bar_index=last_bar.index if last_bar is not None else None,
                    timestamp=last_bar.timestamp if last_bar is not None else None,
                    context={"order_ids": [order.order_id for order in expired]},
                )
            )

        if last_bar is None:  # pragma: no cover - validator rejects empty data
            raise StrategyError("no bars were processed")
        final_valuation = portfolio.valuation({snapshot.symbol: last_bar.close})
        final_equity = final_valuation.equity
        open_positions = final_valuation.positions
        for position in open_positions:
            warnings.append(
                WarningRecord(
                    code="UNCLOSED_POSITION",
                    message=(
                        f"position in {position.symbol} remains open at end of data: "
                        f"quantity={position.quantity}"
                    ),
                    bar_index=last_bar.index,
                    timestamp=last_bar.timestamp,
                    context=position.to_dict(),
                )
            )

        trades = portfolio.trades
        metrics, metric_warnings = compute_performance(
            initial_capital=config.initial_capital,
            final_equity=final_equity,
            equity_curve=equity_curve,
            trades=trades,
            total_fees=portfolio.total_commissions,
            total_slippage=portfolio.total_slippage,
            config=config,
        )
        warnings.extend(metric_warnings)

        assumptions: dict[str, Any] = {
            "engine_version": ENGINE_VERSION,
            "validator_version": VALIDATOR_VERSION,
            "strategy_id": strategy_id,
            "strategy_version": strategy_version,
            "strategy_class": strategy_class,
            "strategy_config": serialize(strategy_config),
            "symbol": snapshot.symbol,
            "execution_model": "next_bar_open_market",
            "order_types": ["market"],
            "long_only": True,
            "short_selling": False,
            "partial_fills": False,
            "intrabar_paths": False,
            "commission": config.commission.to_dict(),
            "slippage": config.slippage.to_dict(),
            "spread": config.spread.to_dict(),
            "total_slippage_definition": (
                "sum(quantity * abs(execution_price - reference_open_price)); "
                "includes configured slippage and half-spread"
            ),
            "realized_pnl_convention": (
                "gross P&L uses execution prices (slippage/spread embedded); "
                "net P&L subtracts commissions only"
            ),
            "gap_policy": config.gap_policy.value,
            "gap_factor": config.gap_factor,
            "market_calendar": config.market_calendar,
            "timestamp_unit": config.timestamp_unit,
            "timestamp_precision": "microsecond_utc",
            "max_open_orders_per_symbol": config.max_open_orders_per_symbol,
            "cash_tolerance": config.cash_tolerance,
            "quantity_tolerance": config.quantity_tolerance,
            "bar_frequency": (
                config.bar_frequency.value if config.bar_frequency is not None else None
            ),
            "periods_per_year": config.periods_per_year,
            "risk_free_rate_annual": config.risk_free_rate_annual,
            "annualization_convention": (
                "volatility/sharpe use sqrt(periods_per_year); "
                "CAGR time basis is return_observations / periods_per_year; "
                "periods_per_year must match the market calendar (for example 252 or 365 "
                "for daily stock sessions vs 24/7 crypto, 52 for weekly bars, 98280-525600 "
                "for minute bars depending on session convention)"
            ),
            "risk_free_rate_convention": "(1 + annual_rate) ** (1 / periods_per_year) - 1",
            "max_drawdown_sign": "negative_decimal",
            "total_pnl_definition": "final_equity - initial_capital (includes unrealized positions and fees)",
            "realized_pnl_definition": (
                "closed-trade P&L; gross uses execution prices, net subtracts allocated commissions"
            ),
            "total_costs_definition": (
                "total_fees + total_slippage; slippage/spread is embedded in execution prices "
                "and is not deducted a second time"
            ),
            "bar_timestamp_convention": "source_timestamp; eligibility enforced by bar_index",
            "data_sha256": snapshot.sha256,
            "data_rows": snapshot.row_count,
            "data_start": snapshot.start_timestamp.isoformat(),
            "data_end": snapshot.end_timestamp.isoformat(),
        }

        status = (
            BacktestStatus.COMPLETED_WITH_WARNINGS if warnings else BacktestStatus.COMPLETED
        )
        total_pnl = float(final_equity) - float(config.initial_capital)
        total_costs = float(portfolio.total_commissions) + float(portfolio.total_slippage)
        return BacktestResult(
            run_id=resolved_run_id,
            strategy_id=strategy_id,
            initial_capital=float(config.initial_capital),
            final_equity=float(final_equity),
            equity_curve=tuple(equity_curve),
            trades=trades,
            orders=order_manager.order_records(),
            executions=tuple(executions),
            total_return=metrics.total_return,
            total_fees=float(portfolio.total_commissions),
            total_slippage=float(portfolio.total_slippage),
            assumptions=assumptions,
            warnings=tuple(warnings),
            status=status,
            metrics=metrics,
            data_snapshot=snapshot,
            open_positions=open_positions,
            total_pnl=total_pnl,
            realized_pnl_gross=float(portfolio.realized_pnl_gross),
            realized_pnl_net=float(portfolio.realized_pnl_net),
            total_costs=total_costs,
        )


def run_backtest(
    data: pd.DataFrame,
    strategy: Strategy,
    config: BacktestConfig,
    *,
    symbol: str = "ASSET",
    run_id: str | None = None,
) -> BacktestResult:
    """Convenience function for running a single backtest."""

    return BacktestEngine().run(
        data,
        strategy,
        config,
        symbol=symbol,
        run_id=run_id,
    )
