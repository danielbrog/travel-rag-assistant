"""The time from API Gateway receiving a request to our code starting (cold start included).

Lambda Web Adapter passes the gateway's request context as the `x-amzn-request-context` header
(JSON), replacing any copy a client sends. Only its `timeEpoch` (ms, the gateway's clock) is read:
the same header holds the visitor's IP and the AWS account id, which are never logged (ADR 0009,
0015). Logged once per question or warm-up, numbers only; no line when there is no header (local
runs, direct invokes). Never raises: it runs in the outermost middleware, outside the error
handlers.
"""

import json
import logging
import time

from starlette.requests import Request

HEADER = "x-amzn-request-context"
PREFIX = {"/api/answer": "timings", "/api/warm": "warm", "/api/warmdb": "warmdb"}
# A sanity window, not a time limit: the gateway's and Lambda's clocks differ slightly (a warm
# copy can come out a little negative), and a slow start can run past the gateway's 30 s.
LOWEST_MS, HIGHEST_MS = -5_000, 900_000

logger = logging.getLogger(__name__)


def log_before_app(request: Request) -> None:
    """Log `<prefix>: before_app_ms=N`, or `=-` when the header has no usable timeEpoch."""
    try:
        prefix = PREFIX.get(request.scope["path"])
        raw = request.headers.get(HEADER)
        if request.method != "POST" or prefix is None or raw is None:
            return
        shown = "-"
        try:
            context = json.loads(raw)
            if context is None:  # not from the gateway (a direct invoke)
                return
            sent = context["timeEpoch"]
            if type(sent) is int:  # not bool, float or str
                ms = time.time_ns() // 1_000_000 - sent  # integers: no float overflow
                if LOWEST_MS <= ms <= HIGHEST_MS:
                    shown = str(ms)
        except Exception:  # any other shape: "-", never the header or the error
            pass
        logger.info("%s: before_app_ms=%s", prefix, shown)
    except Exception:  # never fail a request over a log line
        return
