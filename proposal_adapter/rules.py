"""Static rule compiler and deterministic evaluator for StrategyProposal v1.

Supports:
- Comparison operators: ``LESS_THAN``, ``LESS_THAN_OR_EQUAL``, ``GREATER_THAN``,
  ``GREATER_THAN_OR_EQUAL``, ``EQUAL``, ``NOT_EQUAL``.
- Recursive logical groups: ``AND``, ``OR`` (minimum 2 child rules).

Never uses ``eval``, ``exec``, or dynamic code execution.
All comparisons evaluate against feature values from the same completed bar.
Warm-up ``NaN`` values never trigger any condition (always return ``False``).
"""

from __future__ import annotations

import math
import operator as op_module
import re
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from .exceptions import RuleCompilationError

FEATURE_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")

COMPARISON_OPS: Mapping[str, Callable[[float, float], bool]] = {
    "LESS_THAN": op_module.lt,
    "LESS_THAN_OR_EQUAL": op_module.le,
    "GREATER_THAN": op_module.gt,
    "GREATER_THAN_OR_EQUAL": op_module.ge,
    "EQUAL": op_module.eq,
    "NOT_EQUAL": op_module.ne,
}

GROUP_OPS = frozenset({"AND", "OR"})


@dataclass(frozen=True)
class CompiledRule:
    """Validated leaf comparison rule."""

    feature: str
    operator: str
    value: float

    def evaluate(self, feature_values: Mapping[str, float]) -> bool:
        if self.feature not in feature_values:
            raise RuleCompilationError(
                f"missing feature value for {self.feature!r} at evaluation bar"
            )
        raw = feature_values[self.feature]
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise RuleCompilationError(
                f"feature value for {self.feature!r} must be numeric, got {type(raw).__name__}"
            )
        current = float(raw)
        if math.isnan(current):
            # Explicit warm-up policy: NaN never triggers any condition.
            return False
        if not math.isfinite(current):
            raise RuleCompilationError(
                f"non-finite feature value {current!r} for {self.feature!r}"
            )
        return bool(COMPARISON_OPS[self.operator](current, self.value))

    def referenced_features(self) -> frozenset[str]:
        return frozenset({self.feature})

    def to_dict(self) -> dict[str, Any]:
        return {
            "feature": self.feature,
            "operator": self.operator,
            "value": self.value,
        }


@dataclass(frozen=True)
class CompiledRuleGroup:
    """Validated recursive AND/OR rule group."""

    operator: str
    rules: tuple[CompiledRule | "CompiledRuleGroup", ...]

    def evaluate(self, feature_values: Mapping[str, float]) -> bool:
        # Evaluate every child against the exact same completed bar's values.
        results = [child.evaluate(feature_values) for child in self.rules]
        if self.operator == "AND":
            return all(results)
        return any(results)

    def referenced_features(self) -> frozenset[str]:
        out: set[str] = set()
        for child in self.rules:
            out.update(child.referenced_features())
        return frozenset(out)

    def to_dict(self) -> dict[str, Any]:
        return {
            "operator": self.operator,
            "rules": [child.to_dict() for child in self.rules],
        }


CompiledCondition = CompiledRule | CompiledRuleGroup


def compile_condition(
    raw: Any,
    *,
    known_features: frozenset[str] | set[str],
    context: str = "condition",
) -> CompiledCondition:
    """Recursively validate and compile a rule or rule group into an immutable AST."""

    if not isinstance(raw, Mapping):
        raise RuleCompilationError(
            f"{context} must be a JSON object mapping, got {type(raw).__name__}"
        )
    if "operator" not in raw or not isinstance(raw["operator"], str):
        raise RuleCompilationError(f"{context} requires a string 'operator' field")
    op_name = raw["operator"]

    if op_name in GROUP_OPS:
        allowed_keys = {"operator", "rules"}
        extra = set(raw.keys()) - allowed_keys
        if extra:
            raise RuleCompilationError(
                f"{context} group has unexpected keys: {sorted(extra)}"
            )
        raw_rules = raw.get("rules")
        if not isinstance(raw_rules, (list, tuple)) or len(raw_rules) < 2:
            raise RuleCompilationError(
                f"{context} group {op_name!r} requires a 'rules' list with at least 2 items"
            )
        compiled_children = tuple(
            compile_condition(
                child,
                known_features=known_features,
                context=f"{context}.rules[{idx}]",
            )
            for idx, child in enumerate(raw_rules)
        )
        return CompiledRuleGroup(operator=op_name, rules=compiled_children)

    if op_name in COMPARISON_OPS:
        allowed_keys = {"feature", "operator", "value"}
        extra = set(raw.keys()) - allowed_keys
        if extra:
            raise RuleCompilationError(
                f"{context} rule has unexpected keys: {sorted(extra)}"
            )
        feature = raw.get("feature")
        if not isinstance(feature, str) or not FEATURE_NAME_RE.match(feature):
            raise RuleCompilationError(
                f"{context} has invalid feature identifier {feature!r}"
            )
        if feature not in known_features:
            raise RuleCompilationError(
                f"{context} references unknown or unregistered feature {feature!r}"
            )
        value = raw.get("value")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise RuleCompilationError(
                f"{context} threshold 'value' must be a finite number, got {value!r}"
            )
        threshold = float(value)
        if not math.isfinite(threshold):
            raise RuleCompilationError(
                f"{context} threshold 'value' must be finite, got {value!r}"
            )
        return CompiledRule(feature=feature, operator=op_name, value=threshold)

    raise RuleCompilationError(
        f"{context} uses unsupported operator {op_name!r}; "
        f"supported: {sorted(list(COMPARISON_OPS) + list(GROUP_OPS))}"
    )
