"""Issue references from the exact accepted records of one recovered snapshot."""
from collections.abc import Mapping
from hashlib import sha256
import json
from types import MappingProxyType

from app.agents.base import AgentBatchNotReadyError
from app.data.registry import Category
from app.schemas.agents import AgentResearchContext, EvidenceReference
from app.schemas.research_data import ResearchDataContext


def canonical(value: dict) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def project(context: ResearchDataContext) -> AgentResearchContext:
    bundle = context.bundle
    request = bundle.request
    return AgentResearchContext(
        context.run_id, context.context_version, context.objective, request.window,
        request.instruments, request.timeframe, bundle.market, bundle.news, bundle.macro, bundle.portfolio,
    )


def build_catalogue(context: AgentResearchContext) -> tuple[EvidenceReference, ...]:
    entries = []
    for category, rows in (
        (Category.MARKET, context.market), (Category.NEWS, context.news),
        (Category.MACRO, context.macro), (Category.PORTFOLIO, context.portfolio),
    ):
        for row in rows:
            # Include every category-specific field, including macro period,
            # revision, nested portfolio positions and Decimal representations.
            payload = canonical({"category": category.value, "record": row.model_dump(mode="json")})
            entries.append(EvidenceReference(
                run_id=context.run_id, context_version=context.context_version,
                window=context.window, category=category, source_id=row.source_id,
                source_reference=row.source_reference, revision_number=row.revision_number,
                available_at=row.available_at, observation_digest=sha256(payload.encode()).hexdigest(),
            ))
    if len(set(entries)) != len(entries):
        raise AgentBatchNotReadyError("Ambiguous evidence catalogue")
    return tuple(entries)


def index_catalogue(catalogue: tuple[EvidenceReference, ...]) -> Mapping[int, str]:
    """Keep the original reference values private, separate from agent inputs."""
    return MappingProxyType({id(ref): ref.model_dump_json() for ref in catalogue})
