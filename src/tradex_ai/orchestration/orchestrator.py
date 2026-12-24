import asyncio
from math import isfinite

from ..agents import (
    EventInterpretationAgent, HypothesisAgent, MarketRegimeAgent,
    RiskResearchAgent, SignalDiscoveryAgent, StrategyCriticAgent,
)
from ..agents.base_agent import supplied_refs
from ..schemas import AgentOutput, AgentTask, ResearchSynthesis
from ..synthesis.conflict_resolver import partition
from ..synthesis.deduplicator import candidates
from ..synthesis.engine import available, limitations, synthesize
from ..synthesis.scoring import weights_for
from .result_collector import collect
from .task_builder import build_task

RESEARCH = (HypothesisAgent, MarketRegimeAgent, SignalDiscoveryAgent,
            RiskResearchAgent, EventInterpretationAgent)


def records(items):
    return [item.model_dump(mode="json") for item in items]


class ResearchOrchestrator:
    """Use one instance per active run. Outputs retain original per-task records."""

    def __init__(self, *, mock=True, timeout=60, timeouts=None, retries=1, weights=None):
        self.researchers = [cls(mock=mock) for cls in RESEARCH]
        self.critic = StrategyCriticAgent(mock=mock)
        self.timeouts = {a.agent.value: timeout for a in [*self.researchers, self.critic]}
        if timeouts:
            if set(timeouts) - self.timeouts.keys():
                raise ValueError("Unknown agent timeout")
            self.timeouts.update(timeouts)
        if any(not isfinite(t) or t <= 0 for t in self.timeouts.values()):
            raise ValueError("Timeout must be positive and finite")
        if type(retries) is not int or not 0 <= retries <= 5:
            raise ValueError("Retries must be an integer between 0 and 5")
        self.retries = retries
        self.weights = weights_for(weights)
        self.outputs: dict[str, AgentOutput] = {}

    async def run(self, seed: AgentTask) -> ResearchSynthesis:
        if seed.output_schema != "AgentOutput":
            raise ValueError("Expected AgentOutput as the task output schema")
        supplied_refs(seed)
        notes = []
        self.outputs = {}
        stage = await asyncio.gather(*(
            collect(agent, build_task(seed, agent), self.timeouts[agent.agent], self.retries)
            for agent in self.researchers
        ))
        self.outputs.update((out.task_id, out) for out in stage)
        valid = available(stage)
        items = candidates(seed, valid, notes)
        if items:
            support, opposing, conflicts, risks, findings = partition(seed, valid)
            task = build_task(
                seed, self.critic, candidate_hypotheses=records(items),
                research_findings=records(findings), supporting_findings=records(support),
                contradictory_findings=records(opposing), risk_observations=records(risks),
                unresolved_conflicts=conflicts, research_outputs=records(valid),
                research_limitations=limitations(stage) + notes,
            )
            result = await collect(self.critic, task, self.timeouts[self.critic.agent], self.retries)
            self.outputs[result.task_id] = result
        return synthesize(seed, list(self.outputs.values()), items, notes, self.weights)
