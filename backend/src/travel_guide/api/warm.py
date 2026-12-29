"""The warm-ups: a first question's setup done ahead of it, none of its paid work (ADR 0005, 0008).

POST /api/warm loads the model and embeds one fixed text; on Lambda (DATABASE_URL_PARAMETER set)
it also reads the Neon URL from SSM and builds the STS and Claude clients. It never connects to
Neon, never signs in, never calls Claude. Open on purpose: no access code (the keep-warm ping
can't send one) and no body (Lambda Web Adapter posts direct-invoke events here; whatever they
hold is ignored).

POST /api/warmdb is for a visitor with the access code: the same setup, then a read of today's
question count from Neon and, on Lambda, the Claude sign-in (one Models list request, no message).
It takes no place in the daily cap and never sends a message to Claude.

Each step logs as it finishes, numbers and the zone ID only, never the access code.
"""

import logging
import time
from typing import Annotated

import anthropic
from fastapi import APIRouter, Depends, Request

from travel_guide import answer as a
from travel_guide import aws, guards
from travel_guide.api.answer import (
    AppSettings,
    Store,
    daily_limit,
    get_claude,
    get_store,
    require_access_code,
    resolve_database_url,
)
from travel_guide.api.errors import ApiError
from travel_guide.api.health import Health
from travel_guide.config import Settings
from travel_guide.embeddings import get_embedder
from travel_guide.limits import LATEST_SIGNIN_S

WARM_TEXT = "Where can I go skiing near Banff?"  # fixed: nothing a visitor typed

logger = logging.getLogger(__name__)
router = APIRouter(tags=["warm"])


def warm_copy(settings: Settings, prefix: str) -> None:
    """The setup both routes share; each log line starts with the route's prefix."""
    token = settings.aws_lambda_metadata_token
    zone = aws.zone_id(settings.aws_lambda_metadata_api, token and token.get_secret_value())
    logger.info("%s: zone=%s", prefix, zone or "-")
    step = "model"
    try:
        started = time.perf_counter()
        model = get_embedder()  # load: 0 once this copy has loaded it
        loaded = time.perf_counter()
        logger.info("%s: load_ms=%d", prefix, (loaded - started) * 1000)
        model.embed([WARM_TEXT])
        logger.info("%s: embed_ms=%d", prefix, (time.perf_counter() - loaded) * 1000)
        if settings.database_url_parameter:  # on Lambda: what a first question reads from AWS
            step = "database_url"
            resolve_database_url(settings)  # kept for the next question; never logged
            step = "claude"
            if settings.claude_federation is not None and settings.aws_region:
                aws.prepare_sts(settings.aws_region)
            _ = get_claude(settings).messages  # loads the SDK's messages module; sends nothing
    except Exception as exc:
        logger.warning("%s failed at %s: %s", prefix, step, type(exc).__name__)
        raise ApiError(503, "not_ready", "The guide isn't ready. Please try again later.") from None


@router.post("/warm")
def warm(settings: AppSettings) -> Health:
    warm_copy(settings, "warm")
    return Health(status="ok")


@router.post("/warmdb", dependencies=[Depends(require_access_code)])
def warmdb(
    request: Request,
    store: Annotated[Store, Depends(get_store)],
    claude: Annotated[anthropic.Anthropic, Depends(get_claude)],
    settings: AppSettings,
) -> Health:
    # Set by main.py's middleware as the request reached the app; now, if it didn't run.
    start = getattr(request.state, "started", None) or time.perf_counter()
    memory: guards.CapMemory = request.app.state.cap_memory
    if memory.is_reached():  # as on the answer route: no connection once the cap is seen full
        logger.info("warmdb: daily_limit remembered")
        raise daily_limit()
    warm_copy(settings, "warmdb")
    connecting = time.perf_counter()
    with store.connection() as conn:
        connected = time.perf_counter()
        logger.info("warmdb: connect_ms=%d", (connected - connecting) * 1000)
        day, full = store.cap_state(conn)
    if full:
        logger.info("warmdb: daily_limit reached")
        memory.remember(day)
        raise daily_limit()
    if settings.claude_federation is not None:  # an API key needs no sign-in
        elapsed = time.perf_counter() - start
        if elapsed > LATEST_SIGNIN_S:  # the question signs in itself instead
            logger.info("warmdb: signin skipped elapsed_ms=%d", elapsed * 1000)
            return Health(status="ok")
        signing = time.perf_counter()
        a.sign_in(claude)
        logger.info("warmdb: signin_ms=%d", (time.perf_counter() - signing) * 1000)
    return Health(status="ok")
