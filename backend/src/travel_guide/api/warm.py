"""POST /api/warm: a first question's one-time setup on this copy, none of its paid work.

Loads the model and embeds one fixed text; on Lambda (DATABASE_URL_PARAMETER set) also reads the
Neon URL from SSM and builds the STS and Claude clients. Never connects to Neon, never signs in,
never calls Claude. Open on purpose: no access code (the keep-warm ping can't send one) and no
body (Lambda Web Adapter posts direct-invoke events here; whatever they hold is ignored). Each
step logs as it finishes, numbers and the zone ID only (ADR 0005, 0008).
"""

import logging
import time

from fastapi import APIRouter

from travel_guide import aws
from travel_guide.api.answer import AppSettings, get_claude, resolve_database_url
from travel_guide.api.errors import ApiError
from travel_guide.api.health import Health
from travel_guide.embeddings import get_embedder

WARM_TEXT = "Where can I go skiing near Banff?"  # fixed: nothing a visitor typed

logger = logging.getLogger(__name__)
router = APIRouter(tags=["warm"])


@router.post("/warm")
def warm(settings: AppSettings) -> Health:
    token = settings.aws_lambda_metadata_token
    zone = aws.zone_id(settings.aws_lambda_metadata_api, token and token.get_secret_value())
    logger.info("warm: zone=%s", zone or "-")
    step = "model"
    try:
        started = time.perf_counter()
        model = get_embedder()  # load: 0 once this copy has loaded it
        loaded = time.perf_counter()
        logger.info("warm: load_ms=%d", (loaded - started) * 1000)
        model.embed([WARM_TEXT])
        logger.info("warm: embed_ms=%d", (time.perf_counter() - loaded) * 1000)
        if settings.database_url_parameter:  # on Lambda: what a first question reads from AWS
            step = "database_url"
            resolve_database_url(settings)  # kept for the next question; never logged
            step = "claude"
            if settings.claude_federation is not None and settings.aws_region:
                aws.prepare_sts(settings.aws_region)
            _ = get_claude(settings).messages  # loads the SDK's messages module; sends nothing
    except Exception as exc:
        logger.warning("warm failed at %s: %s", step, type(exc).__name__)
        raise ApiError(503, "not_ready", "The guide isn't ready. Please try again later.") from None
    return Health(status="ok")
