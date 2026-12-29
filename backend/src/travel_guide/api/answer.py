"""POST /api/answer: guards, retrieval, one Claude call, citations (ADR 0015, 0016).

Order: access code (a dependency, so a wrong code is refused before the body is validated; only
unparseable JSON is reported first), body validation, the copy's cap memory (before connecting),
daily cap, retrieval, Claude. The question travels only in the body, never the URL, and is never
logged; logs hold numbers and exception class names only (ADR 0009).
"""

import logging
import time
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated, Literal

import anthropic
import psycopg
from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from travel_guide import answer as a
from travel_guide import aws, guards
from travel_guide.api.errors import ApiError
from travel_guide.config import Settings, get_settings
from travel_guide.db.connection import connect
from travel_guide.followup import get_strategy
from travel_guide.limits import NEON_CONNECT_S, REFUND_CONNECT_S
from travel_guide.prompt import SUGGESTION_MAX_CHARS
from travel_guide.retrieve import MAX_QUESTION_CHARS, Hit, RetrievalError, retrieve
from travel_guide.vocabulary import province_named

MAX_HISTORY = 3
MAX_HISTORY_ANSWER_CHARS = 8000  # accepted; each is cut to 4,000 before it reaches Claude
# How Neon (and Postgres) word a refused password; checked against Neon's pooled host on
# 2026-12-22. psycopg gives no SQLSTATE for a failed connection, so the text is all there is.
PASSWORD_REFUSED = "password authentication failed"

logger = logging.getLogger(__name__)
router = APIRouter(tags=["answer"])


class Exchange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(max_length=MAX_QUESTION_CHARS)
    answer: str = Field(max_length=MAX_HISTORY_ANSWER_CHARS)


class AnswerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=MAX_QUESTION_CHARS)
    history: list[Exchange] = Field(default_factory=list, max_length=MAX_HISTORY)  # oldest first
    province: str | None = None  # set by a narrowing chip; any case or accents
    summary: str = Field(default="", max_length=a.SUMMARY_MAX_CHARS)  # from the last reply
    # From the last reply only, if it had one; a typed "yes" then searches for it.
    suggested_question: str | None = Field(default=None, max_length=SUGGESTION_MAX_CHARS)

    @field_validator("suggested_question")
    @classmethod
    def _blank_is_none(cls, value: str | None) -> str | None:
        return value or None

    @field_validator("province")
    @classmethod
    def _known_province(cls, value: str | None) -> str | None:
        if value is not None and (value := province_named(value)) is None:
            raise ValueError("unknown province")
        return value


class Citation(BaseModel):
    n: int
    article: str
    section: str | None
    url: str
    last_edited: datetime
    kind: Literal["text", "listing"]
    listing_name: str | None
    quote: str  # an excerpt from the cited section, not necessarily the sentence used


class AnswerResponse(BaseModel):
    answer: str  # [n] markers point at citations[n - 1]
    citations: list[Citation]
    provinces: list[str]
    truncated: bool
    summary: str  # send back with the next question; never shown
    suggested_question: str | None  # send back with the next question only


@dataclass
class Store:
    """The database side of a question (the daily cap and retrieval) and of warmdb."""

    url: str
    cap: int

    def connection(self) -> AbstractContextManager[psycopg.Connection]:
        # Autocommit: retrieve() runs its own transaction, never inside one of ours (ADR 0014).
        try:
            return connect(self.url, autocommit=True, connect_timeout=NEON_CONNECT_S)
        except psycopg.OperationalError as exc:
            # The message names the role and host, so it is never logged.
            if PASSWORD_REFUSED in str(exc):
                logger.warning("database password refused: reading the URL again next question")
                aws.forget_parameters()  # the password changed: SSM has the new URL
            raise

    def reserve(self, conn: psycopg.Connection) -> tuple[date, bool]:
        return guards.reserve(conn, self.cap)

    def cap_state(self, conn: psycopg.Connection) -> tuple[date, bool]:
        return guards.cap_state(conn, self.cap)

    def search(
        self, conn: psycopg.Connection, text: str, province: str | None, k: int
    ) -> list[Hit]:
        return retrieve(conn, text, k=k, province=province)

    def refund(self, day: date) -> None:
        try:
            with connect(self.url, autocommit=True, connect_timeout=REFUND_CONNECT_S) as conn:
                guards.refund(conn, day)
        except psycopg.Error as exc:  # best effort: a lost refund costs one place today
            logger.warning("refund failed: %s", type(exc).__name__)


AppSettings = Annotated[Settings, Depends(get_settings)]


def daily_limit() -> ApiError:
    """One reply for both refusals, so a remembered one can't differ from the database's."""
    return ApiError(429, "daily_limit", "The daily demo limit is reached.")


def require_access_code(
    settings: AppSettings, x_access_code: Annotated[str | None, Header()] = None
) -> None:
    expected = settings.access_code
    if expected is None:
        raise ApiError(503, "not_configured", "The guide isn't set up yet.")
    if not guards.access_code_ok(x_access_code, expected.get_secret_value()):
        raise ApiError(401, "access_denied", "The access code is missing or wrong.")


def resolve_database_url(settings: Settings) -> str:
    """On Lambda, the pooled Neon URL from SSM (read on first use, then kept); else DATABASE_URL.

    Only this route follows the parameter: the CLIs keep DATABASE_URL, so a stray variable can
    never point migrate or ingest at the pooled URL.
    """
    if settings.database_url_parameter:
        if not settings.aws_region:  # Lambda always sets it; elsewhere it's a setup fault
            raise ApiError(503, "not_configured", "The guide isn't set up yet.")
        return aws.read_parameter(settings.database_url_parameter, settings.aws_region)
    return settings.database_url


def get_store(settings: AppSettings) -> Store:
    return Store(resolve_database_url(settings), settings.daily_question_cap)


def get_claude(settings: AppSettings) -> anthropic.Anthropic:
    """Federation when its ids are set (any key is then ignored), else the API key."""
    if (fed := settings.claude_federation) is not None:
        if not settings.aws_region:  # Lambda always sets it; elsewhere it's a setup fault
            raise ApiError(503, "not_configured", "The guide isn't set up yet.")
        return a.federated_claude_client(fed, settings.aws_region)
    if (key := settings.anthropic_api_key) is not None:
        return a.claude_client(key.get_secret_value())
    raise ApiError(503, "not_configured", "The guide isn't set up yet.")


@router.post("/answer", dependencies=[Depends(require_access_code)])
def answer(
    request: Request,
    body: AnswerRequest,
    store: Annotated[Store, Depends(get_store)],
    claude: Annotated[anthropic.Anthropic, Depends(get_claude)],
    settings: AppSettings,
) -> AnswerResponse:
    # Set by main.py's middleware as the request reached the app; now, if it didn't run.
    start = getattr(request.state, "started", None) or time.perf_counter()
    memory: guards.CapMemory = request.app.state.cap_memory
    if memory.is_reached():  # this copy saw the cap full today: no connection, no Neon wake-up
        logger.info("daily_limit: remembered")
        raise daily_limit()
    day = None
    answered = False  # set once Claude has replied: from then on the question is spent
    earlier = [x.question for x in body.history]
    # Blank earlier questions are searched as nothing, so they don't make this a follow-up.
    followup = any(q.strip() for q in earlier) or bool(body.suggested_question)
    searches = 0
    try:
        connecting = time.perf_counter()
        with store.connection() as conn:  # closed before the Claude call
            connected = time.perf_counter()
            # Each step logs as it finishes, so a request killed at the timeout still shows how
            # far it got (the search's own steps are logged by retrieve()). setup: from the
            # request reaching the app to the connect (the first SSM read included), not the cold
            # start before it (Lambda's REPORT "Init Duration" and the gateway's time); connect:
            # Neon waking; reserve: the cap's update, Neon's first query on this connection.
            logger.info(
                "timings: setup_ms=%d connect_ms=%d",
                (connecting - start) * 1000,
                (connected - connecting) * 1000,
            )
            today, taken = store.reserve(conn)
            logger.info("timings: reserve_ms=%d", (time.perf_counter() - connected) * 1000)
            if not taken:  # day stays None: a refused question has no place to refund
                logger.info("daily_limit: reached")
                memory.remember(today)
                raise daily_limit()
            day = today

            def search(text: str, k: int) -> list[Hit]:
                nonlocal searches
                searches += 1
                hits = store.search(conn, text, body.province, k)
                return [hit for hit in hits if a.is_wikivoyage(hit)]  # only what we can link to

            hits = get_strategy().retrieve(search, body.question, earlier, body.suggested_question)
        # Before the budget check, so a cold question that runs out of time still logs it.
        # retrieve: from the connect, so the cap and the searches together.
        logger.info("timings: retrieve_ms=%d", (time.perf_counter() - connected) * 1000)
        if not hits and body.province:  # narrowed to a province with nothing that matches
            text = (
                f"The guide doesn't have anything on that in {body.province}. "
                "Try asking without narrowing it to one province."
            )
            return _response(text, [], [], body.summary, None)
        if not hits:  # an unfiltered search always finds something in a loaded database
            raise RetrievalError("no chunks found")
        searched = time.perf_counter()
        timeout = a.claude_timeout(searched - start, settings.claude_federation is not None)
        if timeout is None:  # too late to finish before the gateway's 30 s: refund instead
            # Its own line, so refusals for lack of time count apart from Claude outages.
            logger.warning("out of time: elapsed_ms=%d", (searched - start) * 1000)
            raise a.ClaudeUnavailable("out of time")
        # Before the call, so a request killed mid-call still shows how long Claude had.
        logger.info("timings: claude_timeout_ms=%d", timeout * 1000)
        history = [(x.question, x.answer) for x in body.history]
        message = a.ask_claude(
            claude,
            settings.answer_model,
            body.question,
            history,
            hits,
            a.today(),
            body.summary,
            body.suggested_question,
            timeout,
        )
        answered = True
        result = a.make_answer(message, hits, followup=followup)
    finally:
        if day is not None and not answered:
            store.refund(day)
    logger.info(
        "answer: in=%d out=%d searches=%d chunks=%d search_ms=%d claude_ms=%d truncated=%s "
        "summary=%s suggested=%s",
        result.input_tokens,
        result.output_tokens,
        searches,
        len(hits),
        (searched - start) * 1000,
        (time.perf_counter() - searched) * 1000,
        result.truncated,
        result.summary is not None,
        result.suggested_question is not None,
    )
    citations = [
        Citation(
            n=n,
            article=hit.article_title,
            section=hit.section,
            url=hit.source_url,
            last_edited=hit.last_edited,
            kind=hit.chunk_kind,
            listing_name=hit.listing_name,
            quote=a.quote(hit),
        )
        for n, hit in enumerate(result.cited, start=1)
    ]
    summary = result.summary if result.summary is not None else body.summary
    return _response(
        result.text,
        citations,
        result.provinces,
        summary,
        result.suggested_question,
        truncated=result.truncated,
    )


def _response(
    text: str,
    citations: list[Citation],
    provinces: list[str],
    summary: str,
    suggested: str | None,
    *,
    truncated: bool = False,
) -> AnswerResponse:
    """Every 200 reply, so none drops the summary the browser must send back."""
    return AnswerResponse(
        answer=text,
        citations=citations,
        provinces=provinces,
        truncated=truncated,
        summary=summary,
        suggested_question=suggested,
    )
