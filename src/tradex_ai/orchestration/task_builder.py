from ..agents import BaseAgent
from ..schemas import AgentTask


def build_task(seed: AgentTask, agent: BaseAgent, **context) -> AgentTask:
    task = seed.model_copy(deep=True)
    task.task_id = f"{seed.task_id}:{agent.agent.value}"
    task.agent_role = agent.role
    task.constraints.update(context)
    task.objective += (
        f" Perform only the {agent.agent.value} role. Prefix opposing findings "
        "with 'Contradiction:' and supporting findings with 'Support:'."
    )
    if agent.agent.value == "HYPOTHESIS":
        task.objective += (
            " Use one 'Hypothesis: <proposed logic>' finding per distinct candidate. "
            "Keep counterevidence in separate findings."
        )
    return task
