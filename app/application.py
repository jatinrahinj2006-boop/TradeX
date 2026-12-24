import logging
from time import perf_counter

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.v1.endpoints.research import router as research_router
from app.api.v1.endpoints.system import router
from app.core.config import validate_trading_settings
from app.db.connection import DatabaseUnavailable
from app.repositories.research_repository import ResearchConflict
from app.services.research_service import RunNotFound

logger = logging.getLogger("tradex")


def create_app() -> FastAPI:
    validate_trading_settings()
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    app = FastAPI(title="TradeX", description="TradeX research backend", version="1.0.0")
    app.include_router(router)
    app.include_router(research_router)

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
