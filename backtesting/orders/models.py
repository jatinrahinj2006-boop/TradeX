"""Internal order model and conversion to the stable output record."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from ..models import ExecutionRecord, OrderRecord, OrderSide, OrderStatus, OrderType, serialize


@dataclass
class Order:
    """Mutable order used by the order management system."""

    order_id: str
    symbol: str
    side: OrderSide
    order_type: OrderType
    quantity: float
    created_at: datetime
    submitted_at: datetime | None
    signal_bar_index: int
    eligible_bar_index: int
    status: OrderStatus
    filled_quantity: float = 0.0
    average_fill_price: float | None = None
    execution_id: str | None = None
    signal_reason: str = ""
    rejection_reason: str | None = None

    def to_record(self) -> OrderRecord:
        return OrderRecord(
            order_id=self.order_id,
            symbol=self.symbol,
            side=self.side,
            order_type=self.order_type,
            quantity=self.quantity,
            created_at=self.created_at,
            submitted_at=self.submitted_at,
            signal_bar_index=self.signal_bar_index,
            eligible_bar_index=self.eligible_bar_index,
            status=self.status,
            filled_quantity=self.filled_quantity,
            average_fill_price=self.average_fill_price,
            execution_id=self.execution_id,
            signal_reason=self.signal_reason,
            rejection_reason=self.rejection_reason,
        )

    def to_dict(self):
        return serialize(self.to_record())
