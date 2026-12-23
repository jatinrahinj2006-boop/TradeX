# TradeX Backtest Review Dashboard

Static, dependency-free dashboard for inspecting a `BacktestResult` produced by the standalone `backtesting` engine. It renders the stable `BacktestResult.to_dict()` contract and does not recompute trades, costs, or performance metrics.

## Run locally

Generate the sample payload from the deterministic engine example, then serve the dashboard over HTTP:

```bash
python -m frontend.backtesting.export_sample
python -m http.server 8000
```

Open `http://localhost:8000/frontend/backtesting/`.

`sample-result.js` is generated from `examples.backtesting.run_sma_crossover` and must not be edited by hand. Regenerate it whenever the example or result contract changes.

## What the dashboard shows

- Run identity, strategy, symbol, data range, and completion status
- Headline metrics with `—` and explicit "not defined" notes for undefined metrics
- Explicit P&L/cost semantics: total P&L (includes open positions), realized net P&L (closed trades, commissions only), and total costs (fees plus slippage/spread embedded in execution prices and not deducted twice)
- Equity curve positioned by real timestamp spacing (not equal point index), with initial-capital baseline and drawdown panel
- Hover and keyboard-accessible equity observations (`←`, `→`, `Home`, `End`)
- Collapsible equity data table
- Simulation warnings and open positions at the end of the run
- Execution assumptions, including commission, slippage, spread, and gap handling
- Closed trades, orders, and executions with gross/net P&L and cost breakdowns
- Data provenance including row count, timezone, bar interval, gaps, and SHA-256 hash
- Reserved Risk Gate and Agent Context slots for future integrations

## Load another result

Use **Load result JSON** to select any JSON file exported from `BacktestResult.to_dict()`. Before replacing the current view, the dashboard validates the top-level contract and nested payload structure: equity points and finite values, increasing timestamps/bar indices, metrics, trades, orders (including next-bar eligibility), executions, warnings, open positions, and data-snapshot provenance. Invalid files show an error banner without clearing the currently loaded result.

Reset to the deterministic sample with **Reset sample**.

## JavaScript integration API

The dashboard exposes `window.TradeXBacktestDashboard`:

```javascript
const dashboard = window.TradeXBacktestDashboard;

dashboard.loadResult(resultPayload, "loaded"); // validates and renders
dashboard.getResult();                         // current validated payload
dashboard.resetSample();

dashboard.setRiskGate({
  verdict: "pass",
  max_drawdown: -0.0125,
  note: "Within policy limits",
});

dashboard.setAgentContext({
  thesis: "SMA crossover on synthetic data",
  run_id: "bt-...",
});
```

Pass `null` or no argument to clear an integration slot.

## Files

- `index.html` — semantic dashboard shell
- `styles.css` — dark data-terminal design system and responsive layout
- `app.js` — rendering, chart interaction, JSON loading, and integration API
- `sample-result.js` — generated deterministic sample payload
- `export_sample.py` — regenerates `sample-result.js` from the engine example

No external fonts, CDN scripts, frameworks, or network calls are used.

## Tests

From the repository root:

```bash
python -m pytest tests/backtesting tests/frontend -q -p no:cacheprovider
```

Frontend tests verify that the generated sample matches the engine example, all JavaScript-referenced DOM IDs exist in `index.html`, the documented integration API is present, and the page has no external runtime dependencies.
