from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from examples.backtesting.run_sma_crossover import run_example

FRONTEND = Path(__file__).resolve().parents[2] / "frontend" / "backtesting"
NODE = shutil.which("node")

HARNESS = r"""
const fs = require("fs");
const vm = require("vm");

const appSource = fs.readFileSync(process.argv[2], "utf8");
const payload = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
const spacingPayload = JSON.parse(fs.readFileSync(process.argv[4], "utf8"));

class FakeClassList {
  constructor(owner) { this.owner = owner; }
  add() {
    for (const name of arguments) {
      const current = this.owner.className ? this.owner.className.split(" ") : [];
      if (!current.includes(name)) current.push(name);
      this.owner.className = current.join(" ");
    }
  }
}

class FakeElement {
  constructor(tag) {
    this.tagName = tag;
    this.children = [];
    this.attrs = {};
    this.style = {};
    this.className = "";
    this.textContent = "";
    this.hidden = false;
    this.title = "";
    this.classList = new FakeClassList(this);
  }
  appendChild(child) { this.children.push(child); return child; }
  removeChild(child) {
    const index = this.children.indexOf(child);
    if (index >= 0) this.children.splice(index, 1);
    return child;
  }
  prepend(child) { this.children.unshift(child); }
  get firstChild() { return this.children.length ? this.children[0] : null; }
  setAttribute(key, value) { this.attrs[key] = String(value); }
  addEventListener() {}
  getBoundingClientRect() { return { left: 0, top: 0, width: 780, height: 350 }; }
  get offsetWidth() { return 190; }
}

const elements = new Map();
function elementFor(id) {
  if (!elements.has(id)) elements.set(id, new FakeElement("div"));
  return elements.get(id);
}

const document = {
  readyState: "complete",
  getElementById: elementFor,
  createElement: function (tag) { return new FakeElement(tag); },
  createElementNS: function (_ns, tag) { return new FakeElement(tag); },
  createTextNode: function (text) { const node = new FakeElement("#text"); node.textContent = text; return node; },
  addEventListener: function () {},
};

const sandbox = {
  console,
  Intl,
  Date,
  Math,
  Number,
  String,
  Object,
  Array,
  JSON,
  Error,
  isFinite,
  document,
  window: null,
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(appSource, sandbox);

const api = sandbox.TradeXBacktestDashboard;
if (!api) throw new Error("dashboard API was not exposed");

const results = {};

// Load a valid payload.
api.loadResult(JSON.parse(JSON.stringify(payload)));
results.validLoadOk = true;

// Timestamp-spaced chart: irregular timestamps must not be rendered evenly.
const spacingCopy = JSON.parse(JSON.stringify(spacingPayload));
api.loadResult(spacingCopy);
const chartHost = elementFor("equity-chart");
const svg = chartHost.children.find(function (node) { return node.tagName === "svg"; });
let equityLine = null;
function walk(node) {
  if (!node) return;
  if (node.tagName === "polyline" && node.attrs.class === "equity-line") equityLine = node;
  (node.children || []).forEach(walk);
}
walk(svg);
if (!equityLine) throw new Error("equity line was not rendered");
results.spacingPoints = equityLine.attrs.points;
results.chartViewBoxWidth = svg.attrs.viewBox;

// Invalid nested payloads must be rejected and must not replace the result.
function tryInvalid(mutator, label) {
  const candidate = JSON.parse(JSON.stringify(payload));
  mutator(candidate);
  let rejected = false;
  try {
    api.loadResult(candidate);
  } catch (error) {
    rejected = true;
  }
  const stillCurrent = api.getResult() === spacingCopy;
  results["invalid_" + label] = { rejected: rejected, preserved: stillCurrent };
}

tryInvalid(function (p) { p.equity_curve[0].equity = "bad"; }, "equity_type");
tryInvalid(function (p) { p.equity_curve[1].timestamp = p.equity_curve[0].timestamp; }, "curve_order");
tryInvalid(function (p) { p.metrics.total_return = "bad"; }, "metric_type");
tryInvalid(function (p) { p.trades[0].net_pnl = "bad"; }, "trade_pnl");
tryInvalid(function (p) { p.orders[0].eligible_bar_index = p.orders[0].signal_bar_index - 1; }, "order_eligibility");
tryInvalid(function (p) { p.executions[0].quantity = -1; }, "execution_quantity");
tryInvalid(function (p) { p.warnings = [{ code: "X", message: 3 }]; }, "warning_message");
tryInvalid(function (p) { p.data_snapshot.sha256 = ""; }, "snapshot_sha");
tryInvalid(function (p) { p.open_positions = [{ symbol: "X" }]; }, "open_position");

process.stdout.write(JSON.stringify(results));
"""


def _run_harness(tmp_path: Path, payload: dict, spacing_payload: dict) -> dict:
    script = tmp_path / "harness.js"
    script.write_text(HARNESS, encoding="utf-8")
    payload_path = tmp_path / "payload.json"
    payload_path.write_text(json.dumps(payload), encoding="utf-8")
    spacing_path = tmp_path / "spacing.json"
    spacing_path.write_text(json.dumps(spacing_payload), encoding="utf-8")
    completed = subprocess.run(
        [NODE, str(script), str(FRONTEND / "app.js"), str(payload_path), str(spacing_path)],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(completed.stdout)


@pytest.fixture(scope="module")
def behavior_results(tmp_path_factory):
    if NODE is None:
        pytest.skip("node is required for dashboard behavior tests")
    tmp_path = tmp_path_factory.mktemp("dashboard")
    payload = run_example().to_dict()
    spacing_payload = run_example().to_dict()
    base_point = spacing_payload["equity_curve"][0]
    timestamps = [
        "2024-01-01T00:00:00+00:00",
        "2024-01-02T00:00:00+00:00",
        "2024-01-11T00:00:00+00:00",
    ]
    spacing_payload["equity_curve"] = []
    for index, timestamp in enumerate(timestamps):
        point = dict(base_point)
        point["timestamp"] = timestamp
        point["bar_index"] = index
        point["cash"] = 10000.0
        point["market_value"] = 0.0
        point["equity"] = 10000.0 + index
        point["peak_equity"] = 10000.0 + index
        point["drawdown"] = 0.0
        spacing_payload["equity_curve"].append(point)
    return _run_harness(tmp_path, payload, spacing_payload)


@pytest.mark.skipif(NODE is None, reason="node is required for dashboard behavior tests")
def test_valid_payload_loads_in_node_harness(behavior_results):
    assert behavior_results["validLoadOk"] is True


@pytest.mark.skipif(NODE is None, reason="node is required for dashboard behavior tests")
def test_equity_chart_x_positions_follow_timestamp_spacing(behavior_results):
    # 3 observations at day 0, day 1, and day 10 must occupy 0%, 10%, 100% of
    # the plot width. A point-index axis would incorrectly put the middle
    # observation at 50%.
    points = behavior_results["spacingPoints"].strip().split(" ")
    xs = [float(pair.split(",")[0]) for pair in points]
    assert len(xs) == 3
    assert xs[0] == pytest.approx(66.0, abs=0.02)
    assert xs[1] == pytest.approx(66.0 + 0.1 * (780.0 - 66.0 - 22.0), abs=0.05)
    assert xs[2] == pytest.approx(780.0 - 22.0, abs=0.02)


@pytest.mark.skipif(NODE is None, reason="node is required for dashboard behavior tests")
def test_invalid_nested_payloads_are_rejected_without_replacing_result(behavior_results):
    invalid_keys = [key for key in behavior_results if key.startswith("invalid_")]
    assert len(invalid_keys) == 9
    for key in invalid_keys:
        outcome = behavior_results[key]
        assert outcome["rejected"] is True, f"{key} was not rejected"
        assert outcome["preserved"] is True, f"{key} replaced the current result"


def test_dashboard_explains_pnl_and_cost_semantics_and_validates_nested_fields():
    js = (FRONTEND / "app.js").read_text(encoding="utf-8")
    assert "Realized P&L (net)" in js
    assert "total P&L (incl. open positions)" in js
    assert "slippage/spread is embedded in execution prices" in js
    assert "not deducted a second time" in js
    assert "validateEquityCurve" in js
    assert "validateTrades" in js
    assert "validateOrders" in js
    assert "validateExecutions" in js
    assert "validateSnapshot" in js
