from ..providers.config import Agent
from .base_agent import BaseAgent


class MarketRegimeAgent(BaseAgent):
    agent = Agent.MARKET_REGIME
    context_fields = ("market_data",)
