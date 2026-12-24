import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from tradex_ai.proposals import Readiness, ready_json
from tradex_ai.schemas import StrategyProposal

ROOT = Path(__file__).resolve().parents[1]


def test_ready_export():
    result = Readiness.model_validate_json((ROOT / "docs/proposal_ready.json").read_bytes())
    payload = json.loads(ready_json(result))
    assert payload == json.loads((ROOT / "examples/strategy_proposal_v1.json").read_bytes())
    with pytest.raises(ValidationError):
        StrategyProposal.model_validate(dict(payload, proposal_version="v2"))
    result.proposal.critic_verdict = "REVISE"
    with pytest.raises(ValueError):
        ready_json(result)


@pytest.mark.parametrize("change", [
    {"status": "DRAFT"}, {"eligible_for_backtesting": False}, {"proposal": None},
    {"missing": ["final_review"]}, {"reasons": ["Incomplete"]}, {"critic_verdict": "REVISE"},
])
def test_block_export(change):
    result = Readiness.model_validate_json((ROOT / "docs/proposal_ready.json").read_bytes())
    with pytest.raises(ValueError):
        ready_json(result.model_copy(update=change))
