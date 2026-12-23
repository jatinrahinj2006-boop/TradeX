from __future__ import annotations

import json
import re
from pathlib import Path

from examples.backtesting.run_sma_crossover import run_example

FRONTEND = Path(__file__).resolve().parents[2] / "frontend" / "backtesting"


def _dashboard_html() -> str:
    return (FRONTEND / "index.html").read_text(encoding="utf-8")


def _dashboard_js() -> str:
    return (FRONTEND / "app.js").read_text(encoding="utf-8")


def _sample_payload() -> dict:
    content = (FRONTEND / "sample-result.js").read_text(encoding="utf-8")
    prefix = "/* Generated from examples.backtesting.run_sma_crossover. Do not edit by hand. */"
    assert content.startswith(prefix)
    assignment = content[len(prefix) :].strip()
    assert assignment.startswith("window.TRADEX_SAMPLE_RESULT = ")
    assert assignment.endswith(";")
    return json.loads(assignment[len("window.TRADEX_SAMPLE_RESULT = ") : -1])


def test_generated_sample_matches_engine_example():
    assert _sample_payload() == run_example().to_dict()


def test_all_referenced_dom_ids_exist_and_are_unique():
    html = _dashboard_html()
    js = _dashboard_js()

    html_ids = re.findall(r'\bid="([^"]+)"', html)
    assert len(html_ids) == len(set(html_ids)), "duplicate HTML ids"

    referenced_ids = set(re.findall(r'\$\("([^"]+)"\)', js))
    referenced_ids.update(re.findall(r'getElementById\("([^"]+)"\)', js))
    assert referenced_ids, "dashboard script should reference DOM elements"
    missing = sorted(referenced_ids - set(html_ids))
    assert missing == [], f"JavaScript references missing HTML ids: {missing}"


def test_dashboard_has_no_external_runtime_dependencies():
    html = _dashboard_html()
    js = _dashboard_js()
    css = (FRONTEND / "styles.css").read_text(encoding="utf-8")

    combined = "\n".join([html, js, css])
    # The SVG namespace is an XML identifier, not a network request.
    network_text = combined.replace("http://www.w3.org/2000/svg", "")
    assert "http://" not in network_text
    assert "https://" not in network_text
    assert "//cdn" not in network_text.lower()
    assert "<script src=\"./sample-result.js\"></script>" in html
    assert "<script src=\"./app.js\"></script>" in html
    assert 'href="./styles.css"' in html


def test_dashboard_exposes_integration_api_and_safe_rendering():
    js = _dashboard_js()
    for method in ("loadResult", "getResult", "resetSample", "setRiskGate", "setAgentContext"):
        assert method in js
    assert "window.TradeXBacktestDashboard" in js
    # Render untrusted result content through DOM text nodes, not HTML injection.
    assert "innerHTML" not in js
    assert "outerHTML" not in js
    assert "not defined" in js.lower()


def test_dashboard_surfaces_required_result_sections():
    html = _dashboard_html()
    for section_id in (
        "metric-grid",
        "equity-chart",
        "warnings-list",
        "open-positions",
        "assumptions-grid",
        "trades-table",
        "orders-table",
        "executions-table",
        "provenance-grid",
        "risk-gate-slot",
        "agent-context-slot",
    ):
        assert f'id="{section_id}"' in html
