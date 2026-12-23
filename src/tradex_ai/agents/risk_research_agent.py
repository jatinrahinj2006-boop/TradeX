from ..providers.config import Agent
from .base_agent import BaseAgent


class RiskResearchAgent(BaseAgent):
    agent = Agent.RISK_RESEARCH
    context_fields = ("market_data", "portfolio_information",)
