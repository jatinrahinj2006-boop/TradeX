"""Synchronous, read-only execution against one recovered research snapshot."""
from collections.abc import Mapping
from uuid import UUID

from pydantic import ValidationError

from app.agents.base import AgentBatchNotReadyError, AgentExecutionError, AgentOutputError
from app.agents.evidence import build_catalogue, index_catalogue, project
from app.agents.registry import AgentRegistry, Registration
from app.agents.validation import validate_findings
from app.repositories.research_repository import ResearchConflict
from app.schemas.agents import (
    AgentExecutionBatch, AgentExecutionStatus as Status, AgentInput, AgentResult,
    AgentType, FailureCode,
)
from app.schemas.ingestion import DataMode
from app.services import research_data_service, research_service
from app.workflows.state_machine import RunStatus


def _execute(entry: Registration, request: AgentInput, issued: Mapping[int, str]) -> AgentResult:
    execute = entry.verify()
    scope = dict(run_id=request.context.run_id, context_version=request.context.context_version,
                 agent_type=entry.agent_type, agent_version=entry.version)
    try:
        output = execute(request)
    except (ValidationError, AgentOutputError):
        failure = FailureCode.INVALID_OUTPUT
    except (AgentExecutionError, OSError, LookupError, RuntimeError, ValueError):
        failure = FailureCode.EXECUTION_FAILED
    else:
        try:
            findings = validate_findings(output, request, entry.version, issued)
        except AgentOutputError:
            failure = FailureCode.INVALID_OUTPUT
        else:
            return AgentResult(**scope, status=Status.SUCCESS, findings=findings)
    finally:
        entry.verify()
    return AgentResult(**scope, status=Status.FAILED, failure_code=failure)


def execute_research_agents(
    run_id: UUID, *, expected_context_version: int, registry: AgentRegistry,
) -> AgentExecutionBatch:
    """Recover once, execute trusted agents, then guard against concurrent changes."""
    if not isinstance(run_id, UUID) or type(expected_context_version) is not int or expected_context_version < 1:
        raise ValueError("Expected a run UUID and positive context version")
    recovered = research_data_service.recover_research_data(
        run_id, expected_context_version=expected_context_version,
    )
    original = recovered.context
    key = (run_id, expected_context_version)
    if (original is None or (recovered.run_id, recovered.context_version) != key
            or (original.run_id, original.context_version) != key
            or not recovered.quality.report.research_ready
            or original.bundle != recovered.quality.bundle
            or original.bundle.quality_report != recovered.quality.report
            or original.bundle.request.window.data_mode != DataMode.SAMPLE):
        raise AgentBatchNotReadyError("Recovered context is not eligible")
    context = project(original)
    catalogue = build_catalogue(context)
    issued = index_catalogue(catalogue)
    entries = registry.resolve_all()
    results = []
    for entry in entries:
        upstream = ()
        if entry.agent_type == AgentType.STRATEGY_CRITIC:
            if any(result.status != Status.SUCCESS for result in results):
                results.append(AgentResult(
                    run_id=run_id, context_version=expected_context_version,
                    agent_type=entry.agent_type, agent_version=entry.version,
                    status=Status.SKIPPED, failure_code=FailureCode.UPSTREAM_FAILED,
                ))
                break
            upstream = tuple(f for result in results for f in result.findings)
        request = AgentInput(entry.agent_type, context, catalogue, upstream)
        results.append(_execute(entry, request, issued))

    # Catch changes to an earlier registration made by another agent.
    for entry in entries:
        entry.verify()
    batch = AgentExecutionBatch(
        run_id=run_id, context_version=expected_context_version, as_of=context.window.as_of,
        data_mode=context.window.data_mode, results=tuple(results),
    )
    run = research_service.get_run(run_id)
    if ((run.run_id, run.context_version) != key or run.status != RunStatus.RESEARCHING
            or run.objective != context.objective or run.timeframe != context.timeframe
            or tuple(sorted(run.universe)) != context.instruments):
        raise ResearchConflict("Research scope changed during agent execution")
    return batch
