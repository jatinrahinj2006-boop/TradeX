import asyncio
from time import monotonic

from ..agents import BaseAgent
from ..providers.config import ProviderError
from ..schemas import AgentOutput, AgentStatus, AgentTask

TRANSIENT = {"Rate limited", "Provider unavailable", "Request timeout"}


async def collect(agent: BaseAgent, task: AgentTask, timeout: float, retries: int) -> AgentOutput:
    history = []
    for attempt in range(retries + 1):
        start = monotonic()
        try:
            result = await asyncio.wait_for(agent.run(task.model_copy(deep=True)), timeout)
            if (result.run_id, result.task_id, result.agent_role) != (
                task.run_id, task.task_id, task.agent_role
            ):
                raise ValueError("Wrong response identity")
        except Exception as exc:
            message = "Agent execution failed"
            if isinstance(exc, TimeoutError):
                message = "Request timeout"
            elif isinstance(exc, ProviderError) and str(exc) in TRANSIENT:
                message = str(exc)
            result = AgentOutput(
                run_id=task.run_id, task_id=task.task_id, agent_role=task.agent_role,
                status="TIMEOUT" if message == "Request timeout" else "FAILED",
                summary=message, warnings=[message], findings=[], evidence_refs=[],
                confidence=0, assumptions=[], uncertainty=["No validated assessment"],
                elapsed_ms=int((monotonic() - start) * 1000),
                model_version="unavailable", prompt_version="unavailable",
            )
        retryable = result.status == AgentStatus.TIMEOUT or (
            result.status == AgentStatus.FAILED and result.summary in TRANSIENT
        )
        if not retryable or attempt == retries:
            result.warnings.extend(history)
            return result
        history.append(f"Attempt {attempt + 1}: {result.status} ({result.summary}), retried")
        await asyncio.sleep(0.1 * 2 ** attempt)
