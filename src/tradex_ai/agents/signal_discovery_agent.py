from ..providers.config import Agent
from .base_agent import BaseAgent


class SignalDiscoveryAgent(BaseAgent):
    agent = Agent.SIGNAL_DISCOVERY
    context_fields = ("market_data", "technical_indicators",)
