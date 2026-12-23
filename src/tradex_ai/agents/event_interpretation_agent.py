from ..providers.config import Agent
from .base_agent import BaseAgent


class EventInterpretationAgent(BaseAgent):
    agent = Agent.EVENT_INTERPRETATION
    context_fields = ("news_and_events",)
