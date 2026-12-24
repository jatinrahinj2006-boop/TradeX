"""Long-only portfolio accounting with explicit commission allocation."""

from __future__ import annotations

import math
from typing import Mapping

from ..exceptions import AccountingError
from ..models import (
    ExecutionRecord,
    OrderSide,
    PositionSnapshot,
    TradeRecord,
)
from .models import PortfolioValuation, PortfolioView, PositionState


class PortfolioAccounting:
    """Maintain cash, positions, P&L, and cost accounting.

    Execution prices already contain configured slippage and spread costs.
    Commissions are charged separately in cash. Realized gross P&L therefore
    uses execution prices; realized net P&L subtracts commissions only. Slippage
    is reported separately for diagnostics and is never deducted twice.
    """

    def __init__(
        self,
        initial_capital: float,
        cash_tolerance: float = 1e-9,
        quantity_tolerance: float = 1e-9,
    ) -> None:
        if not math.isfinite(float(initial_capital)) or initial_capital <= 0:
            raise AccountingError("initial_capital must be finite and positive")
        if not math.isfinite(float(cash_tolerance)) or cash_tolerance < 0:
            raise AccountingError("cash_tolerance must be finite and non-negative")
        if not math.isfinite(float(quantity_tolerance)) or quantity_tolerance < 0:
            raise AccountingError("quantity_tolerance must be finite and non-negative")
        self._initial_capital = float(initial_capital)
        self._cash = float(initial_capital)
        self._cash_tolerance = float(cash_tolerance)
        self._quantity_tolerance = float(quantity_tolerance)
        self._positions: dict[str, PositionState] = {}
        self._realized_pnl_gross = 0.0
        self._realized_pnl_net = 0.0
        self._total_commissions = 0.0
        self._total_slippage = 0.0
        self._trades: list[TradeRecord] = []
        self._next_trade_number = 1

    @property
    def initial_capital(self) -> float:
        return self._initial_capital

    @property
    def cash(self) -> float:
        return self._cash

    @property
    def realized_pnl_gross(self) -> float:
        return self._realized_pnl_gross

    @property
    def realized_pnl_net(self) -> float:
        return self._realized_pnl_net

    @property
    def total_commissions(self) -> float:
        return self._total_commissions

    @property
    def total_slippage(self) -> float:
        return self._total_slippage

    @property
    def trades(self) -> tuple[TradeRecord, ...]:
        return tuple(self._trades)

    def quantity(self, symbol: str) -> float:
        position = self._positions.get(symbol)
        return position.quantity if position is not None else 0.0

    def view(self) -> PortfolioView:
        return PortfolioView(
            cash=self._cash,
            quantities={
                symbol: position.quantity
                for symbol, position in self._positions.items()
                if position.quantity > 0
            },
        )

    def _mark_price(self, symbol: str, mark_prices: Mapping[str, float]) -> float:
        if symbol not in mark_prices:
            raise AccountingError(f"missing mark price for open position {symbol!r}")
        price = float(mark_prices[symbol])
        if not math.isfinite(price) or price <= 0:
            raise AccountingError(f"invalid mark price for {symbol!r}: {price}")
        return price

    def valuation(self, mark_prices: Mapping[str, float]) -> PortfolioValuation:
        """Return marked-to-market cash, positions, and equity."""

        market_value = 0.0
        snapshots: list[PositionSnapshot] = []
        for symbol, position in self._positions.items():
            if position.quantity <= 0:
                continue
            price = self._mark_price(symbol, mark_prices)
            position_market_value = position.quantity * price
            market_value += position_market_value
            unrealized_gross = (price - position.average_entry_price) * position.quantity
            unrealized_net = unrealized_gross - position.entry_fees_remaining
            snapshots.append(
                PositionSnapshot(
                    symbol=symbol,
                    quantity=position.quantity,
                    average_entry_price=position.average_entry_price,
                    market_price=price,
                    market_value=position_market_value,
                    unrealized_gross_pnl=unrealized_gross,
                    unrealized_net_pnl=unrealized_net,
                    entry_commissions_remaining=position.entry_fees_remaining,
                )
            )
        equity = self._cash + market_value
        return PortfolioValuation(
            cash=self._cash,
            market_value=market_value,
            equity=equity,
            positions=tuple(snapshots),
        )

    def _next_trade_id(self) -> str:
        trade_id = f"TRD-{self._next_trade_number:06d}"
        self._next_trade_number += 1
        return trade_id

    def _validate_execution(self, execution: ExecutionRecord) -> None:
        for name, value in (
            ("quantity", execution.quantity),
            ("execution_price", execution.execution_price),
            ("commission", execution.commission),
            ("slippage_cost", execution.slippage_cost),
        ):
            if not math.isfinite(float(value)):
                raise AccountingError(f"execution {execution.execution_id} has non-finite {name}")
        if execution.quantity <= 0:
            raise AccountingError(f"execution {execution.execution_id} quantity must be positive")
        if execution.execution_price <= 0:
            raise AccountingError(
                f"execution {execution.execution_id} price must be positive"
            )
        if execution.commission < 0:
            raise AccountingError(
                f"execution {execution.execution_id} commission must be non-negative"
            )
        if execution.slippage_cost < 0:
            raise AccountingError(
                f"execution {execution.execution_id} slippage_cost must be non-negative"
            )

    def apply_fill(self, execution: ExecutionRecord) -> TradeRecord | None:
        """Apply exactly one simulated execution atomically.

        Returns a :class:`TradeRecord` when the execution closes part or all of
        a long position, otherwise ``None``.
        """

        self._validate_execution(execution)
        if execution.side is OrderSide.BUY:
            return self._apply_buy(execution)
        if execution.side is OrderSide.SELL:
            return self._apply_sell(execution)
        raise AccountingError(f"unsupported order side: {execution.side!r}")

    def _apply_buy(self, execution: ExecutionRecord) -> None:
        required_cash = execution.quantity * execution.execution_price + execution.commission
        if required_cash > self._cash + self._cash_tolerance:
            raise AccountingError(
                f"insufficient cash for execution {execution.execution_id}: "
                f"required={required_cash}, available={self._cash}"
            )

        position = self._positions.get(execution.symbol)
        if position is None:
            position = PositionState(symbol=execution.symbol)
            self._positions[execution.symbol] = position

        if position.quantity <= 0:
            position.opened_at = execution.timestamp
            position.opened_bar_index = execution.bar_index
            new_quantity = execution.quantity
            new_average_price = execution.execution_price
        else:
            new_quantity = position.quantity + execution.quantity
            new_average_price = (
                position.quantity * position.average_entry_price
                + execution.quantity * execution.execution_price
            ) / new_quantity

        position.quantity = new_quantity
        position.average_entry_price = new_average_price
        position.entry_fees_remaining += execution.commission
        position.entry_slippage_remaining += execution.slippage_cost

        self._cash -= required_cash
        self._total_commissions += execution.commission
        self._total_slippage += execution.slippage_cost
        if self._cash < 0 and abs(self._cash) <= self._cash_tolerance:
            self._cash = 0.0

    def _apply_sell(self, execution: ExecutionRecord) -> TradeRecord:
        position = self._positions.get(execution.symbol)
        if position is None or position.quantity <= 0:
            raise AccountingError(
                f"insufficient position for SELL execution {execution.execution_id}"
            )
        if execution.quantity > position.quantity + self._quantity_tolerance:
            raise AccountingError(
                f"sell quantity {execution.quantity} exceeds position {position.quantity} "
                f"for execution {execution.execution_id}"
            )
        # Quantities within tolerance are clipped to the held quantity so an
        # execution can never credit cash for more shares than are held.
        closing_quantity = min(float(execution.quantity), position.quantity)
        resulting_cash = (
            self._cash + closing_quantity * execution.execution_price - execution.commission
        )
        if resulting_cash < -self._cash_tolerance:
            raise AccountingError(
                f"insufficient cash for SELL execution {execution.execution_id}: "
                f"resulting_cash={resulting_cash}"
            )

        fraction = (
            1.0
            if closing_quantity >= position.quantity
            else closing_quantity / position.quantity
        )
        entry_commission = position.entry_fees_remaining * fraction
        entry_slippage = position.entry_slippage_remaining * fraction

        entry_timestamp = position.opened_at
        entry_bar_index = position.opened_bar_index
        average_entry_price = position.average_entry_price

        gross_pnl = (execution.execution_price - average_entry_price) * closing_quantity
        net_pnl = gross_pnl - entry_commission - execution.commission

        remaining_quantity = position.quantity - closing_quantity
        if remaining_quantity <= 0:
            remaining_quantity = 0.0
            position.average_entry_price = 0.0
            position.entry_fees_remaining = 0.0
            position.entry_slippage_remaining = 0.0
            position.opened_at = None
            position.opened_bar_index = None
        else:
            # Preserve any residual quantity; do not erase it based on a cash
            # tolerance. Entry cost allocations remain proportional.
            position.average_entry_price = average_entry_price
            position.entry_fees_remaining = max(
                0.0, position.entry_fees_remaining - entry_commission
            )
            position.entry_slippage_remaining = max(
                0.0, position.entry_slippage_remaining - entry_slippage
            )
        position.quantity = remaining_quantity

        if resulting_cash < 0 and abs(resulting_cash) <= self._cash_tolerance:
            resulting_cash = 0.0
        self._cash = resulting_cash
        self._total_commissions += execution.commission
        self._total_slippage += execution.slippage_cost
        self._realized_pnl_gross += gross_pnl
        self._realized_pnl_net += net_pnl

        trade = TradeRecord(
            trade_id=self._next_trade_id(),
            symbol=execution.symbol,
            direction="long",
            entry_timestamp=entry_timestamp,
            entry_bar_index=entry_bar_index,
            exit_timestamp=execution.timestamp,
            exit_bar_index=execution.bar_index,
            quantity=closing_quantity,
            entry_price=average_entry_price,
            exit_price=execution.execution_price,
            gross_pnl=gross_pnl,
            entry_commission=entry_commission,
            exit_commission=execution.commission,
            total_commissions=entry_commission + execution.commission,
            slippage_cost=entry_slippage + execution.slippage_cost,
            net_pnl=net_pnl,
        )
        self._trades.append(trade)
        return trade
