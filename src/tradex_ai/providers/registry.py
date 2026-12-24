from types import MappingProxyType

from ..schemas import AgentRole
from .base import Provider
from .config import ENDPOINTS, Agent, Assignment, ProviderError, configure, environment
from .factory import build
from .mock_provider import MockProvider

# Step 2 wire labels stay stable until a coordinated schema migration.
ASSIGNMENTS = MappingProxyType({
    Agent.HYPOTHESIS: ("NVIDIA", AgentRole.STRATEGY_RESEARCHER),
    Agent.MARKET_REGIME: ("NVIDIA", AgentRole.MARKET_ANALYST),
    Agent.SIGNAL_DISCOVERY: ("NVIDIA", AgentRole.TECHNICAL_ANALYST),
    Agent.RISK_RESEARCH: ("GROQ", AgentRole.MACRO_ANALYST),
    Agent.EVENT_INTERPRETATION: ("GROQ", AgentRole.NEWS_ANALYST),
    Agent.STRATEGY_CRITIC: ("GROQ", AgentRole.RISK_CRITIC),
})


def _assignment(agent: Agent | AgentRole | str, env: dict[str, str]) -> Assignment:
    if agent in AgentRole:
        agent = next(a for a, (_, role) in ASSIGNMENTS.items() if role == agent)
    agent = Agent(agent)
    provider, role = ASSIGNMENTS[agent]
    variable = f"{agent}_PROVIDER"
    provider = env.get(variable, provider).strip().upper()
    if provider not in ENDPOINTS:
        raise ProviderError(f"Invalid {variable}")
    return Assignment(agent, role, provider)


def assignment(agent: Agent | AgentRole | str) -> Assignment:
    return _assignment(agent, environment())


def resolve(agent: Agent | AgentRole | str, *, mock: bool = False) -> Provider:
    env = environment()
    binding = _assignment(agent, env)
    if mock:
        return MockProvider(binding)
    return build(configure(binding, env))
