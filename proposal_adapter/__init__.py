"""StrategyProposal v1 → Backtesting adapter public API."""

from .adapter import (
    ProposalRuleStrategy,
    SIGNAL_SEMANTICS,
    compile_proposal_to_signal_series,
    load_proposal_json,
)
from .exceptions import (
    FeatureRegistryError,
    ProposalAdapterError,
    ProposalValidationError,
    RuleCompilationError,
    SizingConfigurationError,
    UntrustedHandoffError,
)
from .features import (
    DEFAULT_FEATURE_SPECS,
    FeatureDefinition,
    FeatureRegistry,
    FeatureSpec,
    simple_return,
)
from .provenance import TrustedProposalHandoff, verify_handoff
from .rules import (
    COMPARISON_OPS,
    GROUP_OPS,
    CompiledCondition,
    CompiledRule,
    CompiledRuleGroup,
    compile_condition,
)
from .sizing import FixedQuantitySizing
from .validator import (
    ValidatedStrategyProposal,
    parse_timeframe_seconds,
    validate_proposal,
)

__all__ = [
    "COMPARISON_OPS",
    "DEFAULT_FEATURE_SPECS",
    "FeatureDefinition",
    "FeatureRegistry",
    "FeatureRegistryError",
    "FeatureSpec",
    "FixedQuantitySizing",
    "GROUP_OPS",
    "ProposalAdapterError",
    "ProposalRuleStrategy",
    "ProposalValidationError",
    "RuleCompilationError",
    "SIGNAL_SEMANTICS",
    "SizingConfigurationError",
    "TrustedProposalHandoff",
    "UntrustedHandoffError",
    "ValidatedStrategyProposal",
    "compile_condition",
    "compile_proposal_to_signal_series",
    "load_proposal_json",
    "parse_timeframe_seconds",
    "simple_return",
    "validate_proposal",
    "verify_handoff",
]
