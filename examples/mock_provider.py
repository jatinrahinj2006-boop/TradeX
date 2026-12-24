"""Offline provider demonstration. No agent execution or external requests."""

import asyncio

from tradex_ai.providers.registry import resolve
from tradex_ai.schemas import AgentRole, AgentTask

if __name__ == "__main__":
    task = AgentTask(
        run_id="demo", task_id="sample", agent_role=AgentRole.MARKET_ANALYST,
        objective="Check the offline provider contract", context_snapshot_id="empty",
        instrument_scope=["DEMO"], timeframe="1d", time_cutoff="2026-01-01T00:00:00Z",
        allowed_tools=[], constraints={}, output_schema="AgentOutput",
    )
    output = asyncio.run(resolve(task.agent_role, mock=True).complete(task))
    print(output.model_dump_json(indent=2))
