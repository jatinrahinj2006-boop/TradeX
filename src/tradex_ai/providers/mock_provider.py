from ..schemas import AgentTask
from .base import Provider
from .config import Agent, Assignment


class MockProvider(Provider):
    def __init__(self, binding: Assignment):
        super().__init__(binding, "mock")

    async def request(self, task: AgentTask, messages: list[dict[str, str]]) -> str:
        import json

        critic = self.binding.agent == Agent.STRATEGY_CRITIC
        return json.dumps({
            "run_id": task.run_id, "task_id": task.task_id, "agent_role": task.agent_role,
            "status": "PARTIAL", "summary": "REVISE" if critic else "Offline sample",
            "findings": [], "evidence_refs": [], "assumptions": [],
            "uncertainty": ["No analysis performed"], "confidence": 0,
            "warnings": ["Mock response"], "elapsed_ms": 0,
            "model_version": self.model, "prompt_version": self.version,
        })
