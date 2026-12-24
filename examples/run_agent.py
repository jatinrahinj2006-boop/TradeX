"""Print the input and offline output of one selected research agent."""

import argparse
import asyncio

from tradex_ai import agents
from tradex_ai.schemas import AgentTask

EXAMPLES = {
    "hypothesis": (agents.HypothesisAgent, "Identify a testable opportunity"),
    "market_regime": (agents.MarketRegimeAgent, "Classify market conditions"),
    "signal_discovery": (agents.SignalDiscoveryAgent, "Investigate the indicator"),
    "risk_research": (agents.RiskResearchAgent, "Review position risk"),
    "event_interpretation": (agents.EventInterpretationAgent, "Interpret the announcement"),
    "strategy_critic": (agents.StrategyCriticAgent, "Challenge the candidate"),
}


def example(name: str) -> AgentTask:
    cls, objective = EXAMPLES[name]
    stamp = "2026-01-02T12:00:00Z"
    scope = dict(instrument_scope=["DEMO"], timeframe="1d")
    observation = dict(instrument="DEMO", observed_at=stamp)
    context = {}
    if name == "strategy_critic":
        context = {
            "candidate_hypotheses": [dict(
                **scope, hypothesis_id="demo-h", title="Reversal",
                description="Test a possible rebound", proposed_logic="Review low RSI",
                assumptions=[], evidence_refs=["demo-snapshot"], confidence=0.2,
            )],
            "research_findings": [dict(
                claim="Only one RSI observation", evidence_refs=["demo-snapshot"],
                confidence=1,
            )],
        }
    return AgentTask(
        **scope, run_id="example", task_id=name, agent_role=cls().role,
        objective=objective, context_snapshot_id="demo-snapshot", time_cutoff=stamp,
        allowed_tools=[], constraints=context, output_schema="AgentOutput",
        market_data=[dict(**observation, name="close", value=100)],
        technical_indicators=[dict(**observation, name="RSI", value=29)],
        portfolio_information={"positions": {"DEMO": 2}},
        news_and_events=[dict(headline="Demo announcement", source="fixture", published_at=stamp)],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("agent", choices=EXAMPLES)
    name = parser.parse_args().agent
    task = example(name)
    agent = EXAMPLES[name][0](mock=True)
    print(task.model_dump_json(indent=2, exclude_none=True))
    print(asyncio.run(agent.run(task)).model_dump_json(indent=2))
