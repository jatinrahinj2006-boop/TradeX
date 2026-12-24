from ..providers.config import Agent
from ..providers.config import ProviderError
from ..schemas import AgentOutput, AgentTask
from .base_agent import BaseAgent


class StrategyCriticAgent(BaseAgent):
    agent = Agent.STRATEGY_CRITIC
    def context_warnings(self, task: AgentTask) -> list[str]:
        return [
            f"Missing {name}" for name in ("candidate_hypotheses", "research_findings")
            if not task.constraints.get(name)
        ]

    def check_result(self, task: AgentTask, result: AgentOutput) -> None:
        super().check_result(task, result)
        if result.summary == "APPROVE" and (
            self.context_warnings(task) or not any(f.evidence_refs for f in result.findings)
        ):
            raise ProviderError("Unsupported approval")
