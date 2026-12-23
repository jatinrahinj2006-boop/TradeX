"""Synthetic, offline demonstration of one six-agent research run."""

import asyncio

from tradex_ai.orchestration.orchestrator import ResearchOrchestrator
from tradex_ai.schemas import AgentTask


def sample_task() -> AgentTask:
    scope = dict(instrument_scope=["SYNTHETIC"], timeframe="1d")
    stamp = "2026-01-02T12:00:00Z"
    obs = dict(instrument="SYNTHETIC", observed_at=stamp)
    return AgentTask(
        run_id="synthetic-demo", task_id="sample", context_snapshot_id="synthetic-snapshot",
        agent_role="STRATEGY_RESEARCHER", objective="Review this synthetic example only",
        **scope, time_cutoff=stamp, output_schema="AgentOutput", allowed_tools=[],
        market_data=[dict(**obs, name="close", value=100)],
        technical_indicators=[dict(**obs, name="RSI", value=29)],
        portfolio_information={"positions": {"SYNTHETIC": 1}},
        news_and_events=[dict(source="synthetic", headline="Demo release", published_at=stamp)],
        constraints={
            "candidate_hypotheses": [dict(
                **scope, hypothesis_id="synthetic-h1", title="Synthetic rebound hypothesis",
                description="Explore a possible reversal in synthetic data",
                proposed_logic="Investigate rebounds after RSI below 30",
                assumptions=["Synthetic observation only"],
                evidence_refs=["synthetic-snapshot"], confidence=0.3,
            )],
            "research_findings": [
                dict(claim="Support: synthetic RSI is below 30",
                     evidence_refs=["synthetic-snapshot"], confidence=1),
                dict(claim="Contradiction: insufficient history to establish a rebound",
                     evidence_refs=["synthetic-snapshot"], confidence=0.8),
            ],
        },
    )


if __name__ == "__main__":
    pipeline = ResearchOrchestrator(mock=True)
    print(asyncio.run(pipeline.run(sample_task())).model_dump_json(indent=2))
