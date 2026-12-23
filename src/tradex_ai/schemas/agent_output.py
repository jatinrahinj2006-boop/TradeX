from typing import Annotated

from pydantic import Field, StrictInt

from .common import AgentRole, AgentStatus, Confidence, Contract, Text
from .finding import ResearchFinding


class AgentOutput(Contract):
    run_id: Text
    task_id: Text
    agent_role: AgentRole
    status: AgentStatus
    summary: Text
    findings: list[ResearchFinding]
    evidence_refs: list[Text]
    assumptions: list[Text]
    uncertainty: list[Text]
    confidence: Confidence
    warnings: list[Text]
    elapsed_ms: Annotated[StrictInt, Field(ge=0)]
    model_version: Text
    prompt_version: Text
