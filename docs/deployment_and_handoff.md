# Local deployment and handoff

Use Python 3.11 or newer. From the repository root in Windows PowerShell

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:PYTHONPATH = "src"
$env:TRADEX_LIVE_INFERENCE = "0"
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe examples/run_api.py
```

Use one worker. The service binds to 127.0.0.1:8000. The in-memory store
loses all runs when the process restarts. Separate workers cannot share runs.
No provider credentials are required for mock execution.

## Environment

For live work only, copy .env.example to .env if absent. Replace template
placeholders locally. The [README mapping](../README.md#step-3-provider-configuration)
lists every dedicated key and model variable. Each row uses
`<AGENT>_PROVIDER`, `<PROVIDER>_<AGENT>_API_KEY` and
`<PROVIDER>_<AGENT>_MODEL`. Set HYPOTHESIS_PROVIDER, MARKET_REGIME_PROVIDER
and SIGNAL_DISCOVERY_PROVIDER to NVIDIA. Set RISK_RESEARCH_PROVIDER,
EVENT_INTERPRETATION_PROVIDER and STRATEGY_CRITIC_PROVIDER to GROQ.
Keep NVIDIA_BASE_URL=https://integrate.api.nvidia.com/v1 and
GROQ_BASE_URL=https://api.groq.com/openai/v1. Shell settings take precedence.
Run the configuration-only CLI before considering live use.

TRADEX_LIVE_INFERENCE=1 in the server process explicitly enables paid
research requests and a separate final critic call. The optional smoke
test requires TRADEX_ENABLE_LIVE_SMOKE_TEST=1 in its process plus
--confirm-live. Neither flag enables the other.

## API and downstream boundary

Use /docs, /redoc or /openapi.json. Follow the
[PowerShell walkthrough and response examples](strategy_proposal.md).

| Endpoint | Expected behavior |
|---|---|
| GET /health | 200 process status without provider checks |
| POST /api/v1/research/runs | 201 after research completes, 409 duplicate, 422 invalid |
| GET /api/v1/research/runs/{run_id} | 200 stored run, 404 unavailable |
| POST /api/v1/research/runs/{run_id}/proposals | 200 ready or draft, 404 unknown, 409 rejected, 422 invalid or missing review/input |

Check status READY, eligible_for_backtesting true and final APPROVE together.
Validate the nested proposal against the [existing schema](schemas/StrategyProposal.schema.json).
Preserve the exact reviewed conditions. Changes require a new submission.
Agree with the backtesting team on versioning, feature units, symbols,
intervals, lookbacks, missing values, evaluation timing, position sizing,
risk controls, stop precedence and evidence policy before integration.
The service does not backtest, place orders or connect to brokers.

## Security checklist

Local development only. Before any public deployment add authentication,
per-run authorization, TLS, request size limits, rate limits, cost budgets,
retention policies, durable audit records and operational monitoring.
Never put secrets in URLs, tasks, model IDs, examples or diagnostics.
Keep SDK debug logging disabled. The local launcher disables access logs.
Use a secret manager for deployment and rotate credentials shared through
chat or logs. Verify Git tracking and history in the source repository
before sharing. Exclude .env, virtual environments and caches from archives.
Treat claims, external text and returned conditions as untrusted data.
Never evaluate strings as code.
