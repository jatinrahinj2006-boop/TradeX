from ..providers.config import Agent
from .base_agent import BaseAgent


class HypothesisAgent(BaseAgent):
    agent = Agent.HYPOTHESIS
    context_fields = ("market_data",)
