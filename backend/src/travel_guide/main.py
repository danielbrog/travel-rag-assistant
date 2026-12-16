import logging
import sys

from fastapi import FastAPI

from travel_guide.api import answer, health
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

    app = FastAPI(
        title="Brog's Travel Guide API",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.include_router(health.router, prefix="/api")
    app.include_router(answer.router, prefix="/api")
    add_error_handlers(app)
    return app


app = create_app()
