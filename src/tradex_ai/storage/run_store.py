from typing import Literal

from ..schemas import AgentOutput, AgentTask, ResearchSynthesis
from ..schemas.common import Contract


class RunResult(Contract):
    run_id: str
    status: Literal["COMPLETE", "PARTIAL", "FAILED"]
    agent_outputs: dict[str, AgentOutput]
    synthesis: ResearchSynthesis
    critic: AgentOutput | None
    warnings: list[str]


class RunStore:
    """Process-local store. Reserve before awaiting any agent calls."""

    def __init__(self):
        self._runs: dict[str, tuple[AgentTask, RunResult]] = {}
        self._pending: set[str] = set()

    def reserve(self, run_id: str) -> bool:
        if run_id in self._runs or run_id in self._pending:
            return False
        self._pending.add(run_id)
        return True

    def release(self, run_id: str):
        self._pending.discard(run_id)

    def save(self, task: AgentTask, result: RunResult):
        if task.run_id != result.run_id or task.run_id not in self._pending or task.run_id in self._runs:
            raise ValueError("Invalid reservation")
        self._runs[task.run_id] = task, result

    def get(self, run_id: str) -> tuple[AgentTask, RunResult] | None:
        return self._runs.get(run_id)
