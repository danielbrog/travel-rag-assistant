import logging
import sys
import time

from fastapi import FastAPI, Request

from travel_guide import guards
from travel_guide.api import answer, health, warm
from travel_guide.api.before_app import log_before_app
from travel_guide.api.errors import add_error_handlers
from travel_guide.config import get_settings


def configure_logging(level: str) -> None:
    """Send the app's own logs (the travel_guide.* loggers) to stderr at the given level.

    Uvicorn only sets up handlers for its own loggers, so without this, Python prints only
    warnings and errors. Safe to call again: it replaces the handler rather than adding one.
    """
    logger = logging.getLogger("travel_guide")
    logger.setLevel(level)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    logger.handlers = [handler]


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    logger = logging.getLogger("travel_guide")
    if missing := settings.missing_for_answers():  # names only, never values
        logger.warning("answers are off until set: %s", ", ".join(missing))
    elif half := settings.half_set_federation():  # a key is set, so answers still work
        logger.warning("federation ignored, using the API key; missing: %s", ", ".join(half))

    app = FastAPI(
        title="Brog's Travel Guide API",
        docs_url="/api/docs",
        redoc_url=None,
        # A developer tool: the deployed app serves no schema, and so no docs page either.
        openapi_url=None if settings.database_url_parameter else "/api/openapi.json",
    )
    # One per app, so per Lambda copy (ADR 0008); on app.state so each test's app starts empty.
    app.state.cap_memory = guards.CapMemory()
    app.include_router(health.router, prefix="/api")
    app.include_router(answer.router, prefix="/api")
    app.include_router(warm.router, prefix="/api")
    add_error_handlers(app)

    @app.middleware("http")
    async def start_clock(request: Request, call_next):
        # The answer route's time budget counts from here: before the body is read, the access
        # code is checked or the Neon URL is read from SSM (ADR 0015 amendment of 2026-12-21).
        request.state.started = time.perf_counter()
        # Here, not in the route: a request killed later (in the SSM read, say) still logs it.
        log_before_app(request)
        return await call_next(request)

    return app


app = create_app()
