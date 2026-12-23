# Testing and validation

Run in PowerShell from the project root with the virtual environment installed.

```powershell
$env:PYTHONPATH = "src"
$env:TRADEX_LIVE_INFERENCE = "0"
.\.venv\Scripts\python.exe -m compileall -q src examples tests main.py
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m pytest tests/test_api.py tests/test_final_review.py -v
.\.venv\Scripts\python.exe examples/run_research_pipeline.py
.\.venv\Scripts\python.exe examples/smoke_test_providers.py
```

## Verification record

On Windows with Python 3.14.7 the complete regression suite passed 177 tests
including 22 API and final-review tests. The previous 167 tests were retained.
The old generator-only approval expectation was updated to require a final
review. The positive eligibility assertion now runs through the full API.
Compilation and imports of 42 package modules succeeded. pip check reported
no broken requirements. Schema export consistency is covered by pytest.

The synthetic end-to-end test gates all five parallel researchers before
completion. It checks the six stored task identities, evidence, disagreements,
ranking, selected hypothesis, exact final conditions and separate seventh
task. Scripted responses exercise successful approval, revision, rejection,
timeout, authentication failure, empty content and replay of the first task.
The unchanged default mock produces PARTIAL and an ineligible DRAFT.
Additional coverage checks missing context, forbidden review injection,
error sanitization and credential filtering.

## Separate provider diagnostics

Configuration mode verifies local presence, model selection, assignment,
endpoint and credential isolation. All six passed locally. Neither credential
validity nor account access can be established offline.

Live verification is optional and consumes provider quota. Follow the
[explicit two-switch procedure](../README.md#provider-verification-in-powershell).
The CLI sends a short nonfinancial request with an eight-token output limit
once per configured agent. It disables redirects and retries, prints no body
or headers and returns nonzero if any check fails. A successful response
confirms request acceptance only. A model may reject the token limit.
Check model access and IDs manually before attempting another live run.
No live requests were made during Step 7 verification.

## Limits

Tests cannot verify model reasoning, semantic validity of evidence, production
security or trading performance. Text-based conflict detection and duplicate
matching are heuristic. Pydantic and runtime assertions validate data at
boundaries. A dedicated static type checker was not run. The working folder
had no Git metadata, so the secret scan covered available files only.
