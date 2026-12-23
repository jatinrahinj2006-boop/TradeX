"""Structured exceptions for the StrategyProposal v1 → Backtesting adapter."""

from __future__ import annotations

from backtesting.exceptions import BacktestError


class ProposalAdapterError(BacktestError):
    """Base error for all StrategyProposal adapter failures."""


class ProposalValidationError(ProposalAdapterError):
    """Raised when a StrategyProposal payload fails schema or semantic validation."""


class UntrustedHandoffError(ProposalAdapterError):
    """Raised when proposal readiness/export provenance is missing or untrusted."""


class FeatureRegistryError(ProposalAdapterError):
    """Raised when a feature definition or calculation violates the registry."""


class RuleCompilationError(ProposalAdapterError):
    """Raised when a rule or rule group cannot be validated or compiled."""


class SizingConfigurationError(ProposalAdapterError):
    """Raised when explicit engine-side position sizing configuration is invalid."""
