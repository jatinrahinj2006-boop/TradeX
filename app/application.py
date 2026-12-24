import logging
import os
import sys
from pathlib import Path
from time import perf_counter

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute

from app.api.v1.endpoints.backtesting import router as backtesting_router
from app.api.v1.endpoints.research import router as research_router
from app.api.v1.endpoints.system import router
from app.core.config import get_cors_origins, validate_trading_settings
from app.db.connection import DatabaseUnavailable
from app.repositories.research_repository import ResearchConflict
from app.services.research_service import RunNotFound

logger = logging.getLogger("tradex")

_SRC_DIR = str(Path(__file__).resolve().parents[1] / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)


def _include_ai_research_routes(app: FastAPI) -> None:
    """Mount Member 2's AI research routes at their original paths."""
    from tradex_ai.api.app import create_app as create_ai_app

    ai_live = os.getenv("TRADEX_LIVE_INFERENCE") == "1"
    ai_app = create_ai_app(live=ai_live)
    for route in ai_app.routes:
        if isinstance(route, APIRoute) and route.path == "/health":
            continue
        if isinstance(route, APIRoute):
            app.router.routes.append(route)


def create_app() -> FastAPI:
    validate_trading_settings()
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    app = FastAPI(title="TradeX", description="TradeX research backend", version="1.0.0")

    allowed_origins = get_cors_origins()
    if allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=allowed_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["Content-Type", "Authorization"],
        )

    app.include_router(router)
    app.include_router(research_router)
    app.include_router(backtesting_router)
    _include_ai_research_routes(app)

    @app.exception_handler(RunNotFound)
    async def run_not_found(request: Request, exc: RunNotFound):
        return JSONResponse(status_code=404, content={"detail": "Research run not found."})

    @app.exception_handler(ResearchConflict)
    async def research_conflict(request: Request, exc: ResearchConflict):
        return JSONResponse(status_code=409, content={"detail": "Research run conflict."})

    @app.exception_handler(DatabaseUnavailable)
    async def database_unavailable(request: Request, exc: DatabaseUnavailable):
        logger.warning("Database unavailable")
        return JSONResponse(
            status_code=503,
            content={"detail": "Database connection failed. Check your database settings."},
        )

    @app.middleware("http")
    async def log_request(request: Request, call_next):
        started = perf_counter()
        try:
            response = await call_next(request)
        except Exception as exc:
            logger.error("Unexpected request failure (%s)", type(exc).__name__)
            response = JSONResponse(status_code=500, content={"detail": "Internal server error."})
        route = request.scope.get("route")
        logger.info(
            "%s %s status=%d duration_ms=%.1f",
            request.method, getattr(route, "path", "unmatched"), response.status_code,
            (perf_counter() - started) * 1000,
        )
        return response

    return app
