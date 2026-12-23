import os
import re
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import Field, JsonValue, model_validator

from ..agents.base_agent import supplied_refs
from ..orchestration import ResearchOrchestrator
from ..proposals.generator import ProposalRequest, Readiness, generate
from ..proposals.review import review_proposal
from ..providers.config import environment
from ..schemas import AgentRole, AgentTask
from ..schemas.common import Contract, Text
from ..storage.run_store import RunResult, RunStore

ROOT = "/api/v1/research/runs"
SAMPLE = {
    "objective": "Review synthetic observations", "context_snapshot_id": "sample",
    "instrument_scope": ["DEMO"], "timeframe": "1d", "time_cutoff": "2026-01-01T00:00:00Z",
    "constraints": {"candidate_hypotheses": [{
        "hypothesis_id": "demo", "title": "Synthetic reversal", "description": "Synthetic example",
        "instrument_scope": ["DEMO"], "timeframe": "1d", "proposed_logic": "Review RSI reversal",
        "assumptions": [], "evidence_refs": ["sample"], "confidence": 0.3,
    }]},
}
DETAILS = {
    "hypothesis_id": "demo",
    "entry_conditions": {"feature": "RSI", "operator": "LESS_THAN", "value": 30},
    "exit_conditions": {"feature": "RSI", "operator": "GREATER_THAN", "value": 50},
    "risk_controls": ["Require review of exposure"],
}


class ResearchRequest(AgentTask):
    run_id: str = Field(default_factory=lambda: str(uuid4()), pattern=r"^[A-Za-z0-9_-]+$")
    task_id: Text = "research"
    agent_role: AgentRole = AgentRole.STRATEGY_RESEARCHER
    output_schema: Literal["AgentOutput"] = "AgentOutput"
    allowed_tools: list[Text] = Field(default_factory=list)
    constraints: dict[Text, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_context(self):
        if "final_proposal" in self.constraints:
            raise ValueError("Reserved review context")
        supplied_refs(self)
        details = self.constraints.get("strategy_details", {})
        if not isinstance(details, dict):
            raise ValueError("Expected strategy_details indexed by hypothesis ID")
        for key, value in details.items():
            if not isinstance(value, dict) or "hypothesis_id" in value:
                raise ValueError("Invalid strategy details")
            ProposalRequest.model_validate(dict(value, hypothesis_id=key))
        return self


class Health(Contract):
    status: str
    name: str
    version: str


class Error(Contract):
    detail: str


ERRORS = {
    422: {"model": Error, "description": "Invalid request"},
    500: {"model": Error, "description": "Internal failure"},
}
NOT_FOUND = {"model": Error, "description": "Unknown run or hypothesis"}


def guard(model: Contract):
    content = model.model_dump_json()
    if re.search(r"gsk_|nvapi-", content, re.I) or any(
        value and value in content for key, value in environment().items()
        if key.endswith("_API_KEY") and key.startswith(("NVIDIA_", "GROQ_"))
    ):
        raise HTTPException(422, "Sensitive content blocked")


def create_app(store=None, *, live=False) -> FastAPI:
    api = FastAPI(title="TradeX AI Research", version="1.0.0", debug=False)
    runs = store if store is not None else RunStore()

    @api.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        return JSONResponse({"detail": "Invalid request. Check field types and conditions."}, 422)

    @api.middleware("http")
    async def internal_error(request, call_next):
        # Catch before Starlette can re-raise the original exception into server logs.
        try:
            return await call_next(request)
        except Exception:
            return JSONResponse({"detail": "Research service error"}, 500)

    def lookup(run_id):
        record = runs.get(run_id)
        if record is None:
            raise HTTPException(404, "Unknown research run")
        return record

    @api.get("/health", responses={200: {"content": {"application/json": {
        "example": {"status": "ok", "name": api.title, "version": api.version}}}}})
    async def health() -> Health:
        """Check service availability without contacting providers."""
        return Health(status="ok", name=api.title, version=api.version)

    @api.post(ROOT, status_code=201, responses={
        **ERRORS, 409: {"model": Error, "description": "Duplicate run ID"},
    }, openapi_extra={"requestBody": {"content": {"application/json": {"example": SAMPLE}}}})
    async def start(request: ResearchRequest) -> RunResult:
        """Run research to completion. Omit run_id to generate one."""
        guard(request)
        task = AgentTask.model_validate(request.model_dump())
        if not runs.reserve(task.run_id):
            raise HTTPException(409, "Run ID already reserved")
        try:
            pipeline = ResearchOrchestrator(mock=not live)
            synthesis = await pipeline.run(task)
            outputs = pipeline.outputs
            critic = next((o for o in outputs.values() if o.agent_role == AgentRole.RISK_CRITIC), None)
            successful = sum(o.status == "SUCCESS" for o in outputs.values())
            status = "COMPLETE" if successful == 6 else "PARTIAL"
            if not any(o.status in ("SUCCESS", "PARTIAL") for o in outputs.values()):
                status = "FAILED"
            result = RunResult(run_id=task.run_id, status=status, synthesis=synthesis,
                               agent_outputs=outputs, critic=critic, warnings=synthesis.warnings)
            guard(result)
            runs.save(task, result)
            return result
        finally:
            runs.release(task.run_id)

    @api.get(ROOT + "/{run_id}", responses={**ERRORS, 404: NOT_FOUND})
    async def retrieve(run_id: Text) -> RunResult:
        """Read a completed run including original outputs, warnings and the critic."""
        result = lookup(run_id)[1]
        guard(result)
        return result

    @api.post(ROOT + "/{run_id}/proposals", responses={
        **ERRORS, 404: NOT_FOUND, 409: {"model": Readiness, "description": "Rejected candidate"},
        422: {"model": Readiness | Error, "description": "Invalid request or missing details"},
    }, openapi_extra={"requestBody": {"content": {"application/json": {"example": DETAILS}}}})
    async def propose(run_id: Text, request: ProposalRequest, response: Response) -> Readiness:
        """Build a proposal from explicit conditions. Inspect eligibility before handoff."""
        guard(request)
        task, run = lookup(run_id)
        risk = next((o for o in run.agent_outputs.values() if o.agent_role == AgentRole.MACRO_ANALYST), None)
        try:
            result = generate(task, run.synthesis, run.critic, risk, request)
        except LookupError:
            raise HTTPException(404, "Unknown hypothesis") from None
        if result.proposal is not None:
            guard(result)
            result = await review_proposal(task, run.synthesis, result, mock=not live,
                                           outputs=run.agent_outputs.values())
        guard(result)
        response.status_code = {"REJECTED": 409, "NEEDS_INPUT": 422}.get(result.status, 200)
        return result

    return api


app = create_app(live=os.getenv("TRADEX_LIVE_INFERENCE") == "1")
