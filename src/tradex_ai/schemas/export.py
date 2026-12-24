"""Regenerate the six public JSON contracts from the project root."""

import json
from pathlib import Path

from . import (
    AgentOutput, AgentTask, ResearchFinding, ResearchSynthesis,
    StrategyHypothesis, StrategyProposal,
)

MODELS = (
    AgentTask, AgentOutput, ResearchFinding, StrategyHypothesis,
    ResearchSynthesis, StrategyProposal,
)


def export(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for model in MODELS:
        path = directory / f"{model.__name__}.schema.json"
        path.write_text(json.dumps(model.model_json_schema(), indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    export(Path("docs/schemas"))
