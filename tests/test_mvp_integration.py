"""Integration tests for CORS, mounted AI research routes, and proposal-to-backtest API."""

from __future__ import annotations

import copy
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.application import create_app

ROOT = Path(__file__).resolve().parents[1]
PROPOSAL_READY_PATH = ROOT / "docs" / "proposal_ready.json"
FRONTEND_DIR = ROOT / "frontend" / "backtesting"


def _ready_envelope() -> dict:
    return json.loads(PROPOSAL_READY_PATH.read_text(encoding="utf-8"))


def _synthetic_daily_bars(closes: list[float]) -> list[dict]:
    start = datetime(2024, 1, 1, tzinfo=timezone.utc)
    bars: list[dict] = []
    for idx, close in enumerate(closes):
        ts = start + timedelta(days=idx)
        bars.append(
            {
                "timestamp": ts.isoformat(),
                "open": close,
                "high": close + 1.0,
                "low": max(close - 1.0, 0.01),
                "close": close,
                "volume": 1000.0,
            }
        )
    return bars


def _canonical_closes() -> list[float]:
    return [
        100.0, 99.0, 98.0, 97.0, 96.0, 95.0, 94.0, 93.0, 92.0, 91.0,
        90.0, 89.0, 88.0, 87.0, 86.0, 85.0,
        86.0, 88.0, 91.0, 95.0, 100.0, 105.0, 110.0, 115.0,
        112.0, 109.0, 106.0, 103.0, 100.0, 97.0, 94.0, 91.0, 88.0, 85.0,
        82.0, 78.0,
    ]


def _valid_backtest_payload() -> dict:
    return {
        "handoff": {
            "ready_envelope": _ready_envelope(),
            "source_system": "tradex_ai",
            "exported_by": "review_proposal",
            "exported_at": "2026-01-01T12:00:00Z",
            "readiness_reference": "mvp-integration-test",
        },
        "sizing": {"model": "fixed_quantity", "quantity": 10.0},
        "market_data": {
            "symbol": "DEMO",
            "bars": _synthetic_daily_bars(_canonical_closes()),
        },
        "config": {
            "initial_capital": 100_000.0,
            "commission_model": "fixed",
            "commission_fixed_amount": 1.0,
            "slippage_per_share": 0.05,
            "periods_per_year": 252.0,
        },
    }


def _make_client(**env_overrides) -> TestClient:
    env = {
        "LIVE_TRADING_ENABLED": "false",
        "TRADING_MODE": "PAPER",
        "TRADEX_LIVE_INFERENCE": "0",
    }
    env.update(env_overrides)
    with patch.dict(os.environ, env, clear=False):
        return TestClient(create_app())


def test_cors_restricted_to_configured_origins():
    allowed = "https://tradex-preview.example.com"
    client = _make_client(CORS_ALLOWED_ORIGINS=allowed)

    resp_allowed = client.get("/health", headers={"Origin": allowed})
    assert resp_allowed.status_code == 200
    assert resp_allowed.headers.get("access-control-allow-origin") == allowed

    resp_denied = client.get("/health", headers={"Origin": "https://evil.example.com"})
    assert resp_denied.status_code == 200
    assert "access-control-allow-origin" not in resp_denied.headers


def test_cors_disabled_when_unset():
    client = _make_client(CORS_ALLOWED_ORIGINS="")
    resp = client.get("/health", headers={"Origin": "https://any.example.com"})
    assert resp.status_code == 200
    assert "access-control-allow-origin" not in resp.headers


def test_mounted_ai_research_routes_work_in_mock_mode():
    client = _make_client()

    # Core health endpoint preserved
    assert client.get("/health").json() == {"status": "healthy"}

    # Live trading activation remains forbidden
    assert client.post("/api/v1/trading/live/activate").status_code == 403

    sample_request = {
        "run_id": "mvp-smoke-run-1",
        "objective": "Review synthetic observations",
        "context_snapshot_id": "sample",
        "instrument_scope": ["DEMO"],
        "timeframe": "1d",
        "time_cutoff": "2026-01-01T00:00:00Z",
        "constraints": {
            "candidate_hypotheses": [
                {
                    "hypothesis_id": "demo",
                    "title": "Synthetic reversal",
                    "description": "Synthetic example",
                    "instrument_scope": ["DEMO"],
                    "timeframe": "1d",
                    "proposed_logic": "Review RSI reversal",
                    "assumptions": [],
                    "evidence_refs": ["sample"],
                    "confidence": 0.3,
                }
            ]
        },
    }
    created = client.post("/api/v1/research/runs", json=sample_request)
    assert created.status_code == 201
    assert created.json()["run_id"] == "mvp-smoke-run-1"

    fetched = client.get("/api/v1/research/runs/mvp-smoke-run-1")
    assert fetched.status_code == 200
    assert fetched.json()["run_id"] == "mvp-smoke-run-1"

    proposal_resp = client.post(
        "/api/v1/research/runs/mvp-smoke-run-1/proposals",
        json={
            "hypothesis_id": "demo",
            "entry_conditions": {"feature": "RSI", "operator": "LESS_THAN", "value": 30},
            "exit_conditions": {"feature": "RSI", "operator": "GREATER_THAN", "value": 50},
            "risk_controls": ["Require review of exposure"],
        },
    )
    assert proposal_resp.status_code in {200, 409, 422}
    assert "status" in proposal_resp.json()


def test_run_proposal_backtest_success_and_next_bar_semantics():
    client = _make_client()
    payload = _valid_backtest_payload()

    resp = client.post("/api/v1/backtests/run-proposal", json=payload)
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert body["trading_mode"] == "PAPER"
    assert body["live_trading_enabled"] is False
    assert body["risk_gate"]["status"] == "not_implemented"
    assert body["risk_gate"]["verdict"] is None

    result = body["result"]
    assert result["data_snapshot"]["symbol"] == "DEMO"
    assert result["status"] in {"completed", "completed_with_warnings"}
    assert result["orders"], "expected deterministic synthetic series to produce orders"
    for order in result["orders"]:
        assert order["eligible_bar_index"] == order["signal_bar_index"] + 1

    prov = body["provenance"]
    assert prov["adapter"] == "proposal_adapter.v1"
    assert prov["handoff"]["readiness_status"] == "READY"
    assert prov["sizing"] == {"model": "fixed_quantity", "quantity": 10.0}
    assert prov["signal_semantics"]["execution_boundary"] == "next_bar_open"
    assert prov["bar_count"] == len(_canonical_closes())
    assert prov["data_sha256"]


def test_run_proposal_backtest_rejects_raw_or_unready_handoff():
    client = _make_client()
    envelope = _ready_envelope()

    # Raw proposal JSON instead of Readiness envelope
    raw_payload = _valid_backtest_payload()
    raw_payload["handoff"]["ready_envelope"] = envelope["proposal"]
    assert client.post("/api/v1/backtests/run-proposal", json=raw_payload).status_code == 403

    # Non-READY status
    not_ready = copy.deepcopy(envelope)
    not_ready["status"] = "DRAFT"
    p2 = _valid_backtest_payload()
    p2["handoff"]["ready_envelope"] = not_ready
    assert client.post("/api/v1/backtests/run-proposal", json=p2).status_code == 403

    # Non-APPROVE verdict
    rejected = copy.deepcopy(envelope)
    rejected["critic_verdict"] = "REJECT"
    p3 = _valid_backtest_payload()
    p3["handoff"]["ready_envelope"] = rejected
    assert client.post("/api/v1/backtests/run-proposal", json=p3).status_code == 403


def test_run_proposal_backtest_rejects_invalid_sizing_symbol_and_timeframe():
    client = _make_client()

    # Zero/negative sizing
    bad_sizing = _valid_backtest_payload()
    bad_sizing["sizing"]["quantity"] = 0
    assert client.post("/api/v1/backtests/run-proposal", json=bad_sizing).status_code == 422

    # Symbol outside proposal instrument_scope
    bad_symbol = _valid_backtest_payload()
    bad_symbol["market_data"]["symbol"] = "OTHER"
    assert client.post("/api/v1/backtests/run-proposal", json=bad_symbol).status_code == 422

    # Timeframe mismatch (hourly bars for 1d proposal)
    bad_tf = _valid_backtest_payload()
    start = datetime(2024, 1, 1, tzinfo=timezone.utc)
    bad_tf["market_data"]["bars"] = [
        {
            "timestamp": (start + timedelta(hours=i)).isoformat(),
            "open": c,
            "high": c + 1.0,
            "low": c - 1.0,
            "close": c,
            "volume": 1000.0,
        }
        for i, c in enumerate(_canonical_closes())
    ]
    assert client.post("/api/v1/backtests/run-proposal", json=bad_tf).status_code == 422


def test_frontend_api_wiring_preserves_fallback_and_has_no_hardcoded_urls():
    html = (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
    js = (FRONTEND_DIR / "app.js").read_text(encoding="utf-8")

    # Fallback controls preserved
    assert 'id="file-input"' in html
    assert 'id="reset-sample"' in html

    # API controls added
    for el_id in ("api-base-url", "api-check-btn", "api-proposal-input", "api-status-message"):
        assert f'id="{el_id}"' in html

    # API methods exposed
    for fn in ("getApiBaseUrl", "setApiBaseUrl", "checkApi", "runBacktestViaApi"):
        assert fn in js

    # Relative endpoint paths used (no hardcoded production origins)
    assert '"/health"' in js
    assert '"/api/v1/backtests/run-proposal"' in js
    network_text = js.replace("http://www.w3.org/2000/svg", "")
    assert "http://" not in network_text
    assert "https://" not in network_text
