"""Explicit engine-side position sizing configuration.

Natural-language ``position_sizing_assumptions`` and ``risk_controls`` inside
a StrategyProposal are descriptive metadata only and are never parsed into
executable instructions. Callers must supply an explicit sizing configuration.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from .exceptions import SizingConfigurationError


@dataclass(frozen=True)
class FixedQuantitySizing:
    """Explicit fixed positive quantity per entry order."""

    quantity: float

    def __post_init__(self) -> None:
        if isinstance(self.quantity, bool) or not isinstance(self.quantity, (int, float)):
            raise SizingConfigurationError(
                f"fixed quantity must be a finite positive number, got {self.quantity!r}"
            )
        qty = float(self.quantity)
        if not math.isfinite(qty) or qty <= 0.0:
            raise SizingConfigurationError(
                f"fixed quantity must be finite and positive, got {self.quantity!r}"
            )
        object.__setattr__(self, "quantity", qty)

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": "fixed_quantity",
            "quantity": self.quantity,
        }
