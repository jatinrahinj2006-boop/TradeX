from __future__ import annotations

import json

from examples.research.run_sma_sweep import (
    build_example_data,
    build_summary,
    run_example,
)


def test_reproducible_research_sweep_example():
    first = run_example()
    second = run_example()
    assert first.to_dict() == second.to_dict()
    assert first.data_snapshot.row_count == 20
    assert len(first.candidates) == 8
    assert len({candidate.result.run_id for candidate in first.candidates}) == 8
    assert first.best is first.ranked[0].candidate
    assert first.best.signal_series is not None
    assert first.best.result.total_pnl == (
        first.best.result.final_equity - first.best.result.initial_capital
    )
    summary = build_summary(first)
    encoded = json.dumps(summary, sort_keys=True)
    assert json.loads(encoded)["candidate_count"] == 8
    assert summary["best"]["run_id"] == first.best.result.run_id
    assert summary["ranking"][0]["rank"] == 1
    assert summary["ranking"][0]["run_id"] == first.best.result.run_id


def test_research_example_data_is_deterministic():
    first = build_example_data()
    second = build_example_data()
    assert first.equals(second)
    assert len(first) == 20
