"""Local development server. Run from the project root with PYTHONPATH=src."""

import uvicorn

if __name__ == "__main__":
    uvicorn.run("tradex_ai.api.app:app", host="127.0.0.1", port=8000, access_log=False)
