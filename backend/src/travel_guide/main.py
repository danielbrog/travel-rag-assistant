"""FastAPI app for Brog's Travel Guide.

Deployment contract (see ADR 0005):
- Every route carries the /api prefix. CloudFront sends /api/* to API Gateway with the path
  unchanged, so the same URLs work locally, behind the Angular dev proxy and in Lambda.
- In Lambda, uvicorn listens on port 8080 behind AWS Lambda Web Adapter, with
  AWS_LWA_READINESS_CHECK_PATH=/api/health. AWS_LWA_REMOVE_BASE_PATH must stay unset.
- /api/docs and /api/openapi.json are public on purpose: static, no Claude or database calls.
- Questions are only ever sent in a POST body, never in the URL or query string, so the
  uvicorn access log (which records paths) never holds question text (ADR 0009).

Run locally from backend/: uv run uvicorn travel_guide.main:app --reload
"""

import logging
import sys

from fastapi import FastAPI

from travel_guide.api import health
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
    return app


app = create_app()
