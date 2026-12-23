"""Explicit causal feature registry for StrategyProposal v1.

Only explicitly registered features are accepted. No defaults are inferred.

Supported v1 features:
- ``RSI``: indicator ``RSI_WILDER``, source ``close``, positive integral
  lookback (14 in the canonical fixture), unit ``points_0_100``. Reuses the
  causal Wilder implementation in ``research.indicators.rsi``.
- ``RET``: indicator ``SIMPLE_RETURN``, source ``close``, integral lookback
  ``1`` (one-bar close-to-close return ``close[i] / close[i-1] - 1``), unit
  ``fraction``.

Warm-up positions are ``NaN`` and must never trigger rule conditions.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable, Mapping

import numpy as np

from research.indicators import rsi as causal_wilder_rsi

from .exceptions import FeatureRegistryError

REQUIRED_METADATA_KEYS = ("indicator", "source", "lookback_bars", "unit")


def _as_1d_close(values: Any) -> np.ndarray:
    array = np.asarray(values, dtype=float)
    if array.ndim != 1:
        raise FeatureRegistryError("feature source series must be one-dimensional")
    if array.size and not np.isfinite(array).all():
        raise FeatureRegistryError(
            "feature source series contains non-finite values (NaN or inf)"
        )
    return array


def _validate_integral_lookback(raw: Any, *, feature_id: str) -> int:
    if isinstance(raw, bool):
        raise FeatureRegistryError(
            f"feature {feature_id!r} lookback_bars cannot be a boolean"
        )
    if isinstance(raw, int):
        value = raw
    elif isinstance(raw, float):
        if not math.isfinite(raw) or not raw.is_integer():
            raise FeatureRegistryError(
                f"feature {feature_id!r} lookback_bars must be a finite integer, got {raw!r}"
            )
        value = int(raw)
    else:
        raise FeatureRegistryError(
            f"feature {feature_id!r} lookback_bars must be numeric, got {type(raw).__name__}"
        )
    if value <= 0:
        raise FeatureRegistryError(
            f"feature {feature_id!r} lookback_bars must be positive, got {value}"
        )
    return value


def simple_return(close_values: np.ndarray | list[float], lookback: int = 1) -> np.ndarray:
    """Causal one-bar simple close-to-close return: ``close[i] / close[i-1] - 1``.

    Bar index ``0`` is warm-up (``NaN``). Rejects non-positive denominators and
    non-finite inputs. Only current and past observations are accessed.
    """

    if not isinstance(lookback, int) or isinstance(lookback, bool) or lookback != 1:
        raise FeatureRegistryError(
            f"SIMPLE_RETURN currently supports lookback_bars=1 only, got {lookback!r}"
        )
    array = _as_1d_close(close_values)
    result = np.full(array.shape, np.nan, dtype=float)
    if array.size < 2:
        return result
    if np.any(array[:-1] <= 0.0):
        raise FeatureRegistryError(
            "SIMPLE_RETURN requires strictly positive prior close prices"
        )
    result[1:] = (array[1:] / array[:-1]) - 1.0
    if not np.isfinite(result[1:]).all():
        raise FeatureRegistryError("SIMPLE_RETURN produced non-finite values")
    return result


@dataclass(frozen=True)
class FeatureSpec:
    """Canonical specification for one registered v1 feature."""

    feature_id: str
    indicator: str
    source: str
    unit: str
    exact_lookback: int | None
    compute: Callable[[np.ndarray, int], np.ndarray]


@dataclass(frozen=True)
class FeatureDefinition:
    """Validated, concrete feature definition extracted from proposal parameters."""

    feature_id: str
    indicator: str
    source: str
    lookback_bars: int
    unit: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "feature_id": self.feature_id,
            "indicator": self.indicator,
            "source": self.source,
            "lookback_bars": self.lookback_bars,
            "unit": self.unit,
        }


DEFAULT_FEATURE_SPECS: Mapping[str, FeatureSpec] = {
    "RSI": FeatureSpec(
        feature_id="RSI",
        indicator="RSI_WILDER",
        source="close",
        unit="points_0_100",
        exact_lookback=None,
        compute=lambda close_arr, lookback: causal_wilder_rsi(
            _as_1d_close(close_arr), window=lookback
        ),
    ),
    "RET": FeatureSpec(
        feature_id="RET",
        indicator="SIMPLE_RETURN",
        source="close",
        unit="fraction",
        exact_lookback=1,
        compute=lambda close_arr, lookback: simple_return(close_arr, lookback=lookback),
    ),
}


class FeatureRegistry:
    """Registry validating and computing causal features from proposal metadata."""

    def __init__(self, specs: Mapping[str, FeatureSpec] | None = None) -> None:
        self._specs: dict[str, FeatureSpec] = dict(
            DEFAULT_FEATURE_SPECS if specs is None else specs
        )

    @property
    def supported_features(self) -> frozenset[str]:
        return frozenset(self._specs.keys())

    def get_spec(self, feature_id: str) -> FeatureSpec:
        if feature_id not in self._specs:
            raise FeatureRegistryError(
                f"unsupported feature identifier {feature_id!r}; "
                f"supported features: {sorted(self._specs)}"
            )
        return self._specs[feature_id]

    def parse_definitions(self, parameters: Mapping[str, Any]) -> dict[str, FeatureDefinition]:
        """Parse and strictly validate ``feature.<ID>.<field>`` parameter entries."""

        if not isinstance(parameters, Mapping):
            raise FeatureRegistryError("parameters must be a mapping")

        grouped: dict[str, dict[str, Any]] = {}
        for raw_key, value in parameters.items():
            if not isinstance(raw_key, str) or not raw_key.startswith("feature."):
                continue
            parts = raw_key.split(".")
            if len(parts) != 3 or not parts[1] or not parts[2]:
                raise FeatureRegistryError(
                    f"malformed feature parameter key {raw_key!r}; expected 'feature.<ID>.<field>'"
                )
            _, feature_id, field_name = parts
            if field_name not in REQUIRED_METADATA_KEYS:
                raise FeatureRegistryError(
                    f"unsupported feature metadata field {field_name!r} for {feature_id!r}"
                )
            bucket = grouped.setdefault(feature_id, {})
            if field_name in bucket and bucket[field_name] != value:
                raise FeatureRegistryError(
                    f"conflicting metadata for feature {feature_id!r} field {field_name!r}"
                )
            bucket[field_name] = value

        definitions: dict[str, FeatureDefinition] = {}
        for feature_id, meta in sorted(grouped.items()):
            spec = self.get_spec(feature_id)
            missing = [k for k in REQUIRED_METADATA_KEYS if k not in meta]
            if missing:
                raise FeatureRegistryError(
                    f"feature {feature_id!r} missing required metadata fields: {missing}"
                )
            indicator = meta["indicator"]
            source = meta["source"]
            unit = meta["unit"]
            if not isinstance(indicator, str) or indicator != spec.indicator:
                raise FeatureRegistryError(
                    f"feature {feature_id!r} indicator {indicator!r} does not match "
                    f"registered indicator {spec.indicator!r}"
                )
            if not isinstance(source, str) or source != spec.source:
                raise FeatureRegistryError(
                    f"feature {feature_id!r} source {source!r} is unsupported; "
                    f"expected {spec.source!r}"
                )
            if not isinstance(unit, str) or unit != spec.unit:
                raise FeatureRegistryError(
                    f"feature {feature_id!r} unit {unit!r} does not match "
                    f"registered unit {spec.unit!r}"
                )
            lookback = _validate_integral_lookback(
                meta["lookback_bars"], feature_id=feature_id
            )
            if spec.exact_lookback is not None and lookback != spec.exact_lookback:
                raise FeatureRegistryError(
                    f"feature {feature_id!r} requires lookback_bars={spec.exact_lookback}, "
                    f"got {lookback}"
                )
            definitions[feature_id] = FeatureDefinition(
                feature_id=feature_id,
                indicator=indicator,
                source=source,
                lookback_bars=lookback,
                unit=unit,
            )
        return definitions

    def compute(
        self,
        definition: FeatureDefinition,
        source_values: np.ndarray | list[float],
    ) -> np.ndarray:
        """Compute one causal feature series aligned to ``source_values``."""

        spec = self.get_spec(definition.feature_id)
        if definition.indicator != spec.indicator:
            raise FeatureRegistryError(
                f"feature {definition.feature_id!r} indicator mismatch"
            )
        if definition.source != spec.source:
            raise FeatureRegistryError(
                f"feature {definition.feature_id!r} source mismatch"
            )
        if definition.unit != spec.unit:
            raise FeatureRegistryError(
                f"feature {definition.feature_id!r} unit mismatch"
            )
        values = spec.compute(_as_1d_close(source_values), definition.lookback_bars)
        return np.asarray(values, dtype=float)
