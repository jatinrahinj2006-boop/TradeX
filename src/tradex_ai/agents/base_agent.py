from time import monotonic
from typing import ClassVar

from pydantic import TypeAdapter, ValidationError

from ..providers import registry
from ..providers.base import Provider
from ..providers.config import Agent, ProviderError
from ..schemas import (
    AgentOutput, AgentStatus, AgentTask, ResearchFinding, StrategyHypothesis,
)
from ..schemas.common import Text


def supplied_refs(task: AgentTask) -> set[str]:
    context = task.constraints
    refs = set(TypeAdapter(list[Text]).validate_python(context.get("evidence_refs", [])))
    refs.add(task.context_snapshot_id)
    for key, model in (
        ("candidate_hypotheses", StrategyHypothesis),
        ("research_findings", ResearchFinding),
    ):
        records = context.get(key, [])
        if not isinstance(records, list):
            raise ValueError("Expected a context list")
        for item in records:
            refs.update(model.model_validate(item).evidence_refs)
    return refs


class BaseAgent:
    """One independent request. Provider.complete owns prompting and JSON validation."""

    agent: ClassVar[Agent]
    context_fields: ClassVar[tuple[str, ...]] = ()

    def __init__(self, *, mock: bool = True):
        self.mock = mock

    @property
    def role(self):
        return registry.ASSIGNMENTS[self.agent][1]

    def context_warnings(self, task: AgentTask) -> list[str]:
        return [f"Missing {name}" for name in self.context_fields if not getattr(task, name)]

    def check_result(self, task: AgentTask, result: AgentOutput) -> None:
        if result.status in (AgentStatus.PENDING, AgentStatus.RUNNING):
            raise ProviderError("Incomplete provider response")

    async def run(self, task: AgentTask) -> AgentOutput:
        if not isinstance(task, AgentTask):
            raise TypeError("Expected AgentTask")
        if task.agent_role != self.role or task.output_schema != "AgentOutput":
            raise ValueError("Task role or output schema mismatch")

        start = monotonic()
        provider = None
        warnings = self.context_warnings(task)
        timeout = False
        try:
            refs = supplied_refs(task)
            provider = registry.resolve(self.agent, mock=self.mock)
            result = await provider.complete(task)
            self.check_result(task, result)
            cited = set(result.evidence_refs)
            for finding in result.findings:
                cited.update(finding.evidence_refs)
            if not cited <= refs:
                raise ProviderError("Unknown evidence reference")
        except (ProviderError, TimeoutError) as exc:
            timeout = isinstance(exc, TimeoutError) or str(exc) == "Request timeout"
            safe = {
                "Authentication failed", "Rate limited", "Access denied", "Provider unavailable",
                "Malformed JSON", "Invalid AgentOutput", "Invalid critic verdict",
                "Unknown evidence reference", "Unsupported approval", "Incomplete provider response",
            }
            message = str(exc) if str(exc) in safe else "Provider or configuration error"
        except (ValidationError, ValueError):
            message = "Invalid research context or response"
        except Exception:
            message = "Agent execution failed"
        else:
            result.warnings.extend(warnings)
            if warnings and result.status == AgentStatus.SUCCESS:
                result.status = AgentStatus.PARTIAL
            result.elapsed_ms = int((monotonic() - start) * 1000)
            return result

        message = "Request timeout" if timeout else message
        return AgentOutput(
            run_id=task.run_id, task_id=task.task_id, agent_role=self.role,
            status=AgentStatus.TIMEOUT if timeout else AgentStatus.FAILED,
            summary=message, findings=[], evidence_refs=[], assumptions=[],
            uncertainty=["No validated assessment"], confidence=0,
            warnings=[*warnings, message], elapsed_ms=int((monotonic() - start) * 1000),
            model_version=provider.model if provider else "unavailable",
            prompt_version=Provider.version,
        )
