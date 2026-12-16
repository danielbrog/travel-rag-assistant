"""POST /api/answer: guards, retrieval, one Claude call, citations (ADR 0015).

Order: access code (a dependency, so a wrong code is refused before the body is validated; only
unparseable JSON is reported first), body validation, daily cap, retrieval, Claude. The question
travels only in the body, never the URL, and is never logged; logs hold numbers and exception
class names only (ADR 0009).
"""

import logging
import time
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated, Literal

import anthropic
import psycopg
from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, ConfigDict, Field, field_validator

from travel_guide import answer as a
from travel_guide import guards
from travel_guide.api.errors import ApiError
from travel_guide.config import Settings, get_settings
from travel_guide.db.connection import connect
from travel_guide.retrieve import MAX_QUESTION_CHARS, Hit, RetrievalError, retrieve
from travel_guide.vocabulary import province_named

ANSWER_K = 8  # the k the retrieval eval scored
MAX_HISTORY = 3
MAX_HISTORY_ANSWER_CHARS = 8000  # accepted; each is cut to 4,000 before it reaches Claude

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


@dataclass
class Store:
    """The database side of a question: the daily cap and retrieval."""

    url: str
    cap: int

    def connection(self) -> AbstractContextManager[psycopg.Connection]:
        # Autocommit: retrieve() runs its own transaction, never inside one of ours (ADR 0014).
        return connect(self.url, autocommit=True, connect_timeout=5)

    def reserve(self, conn: psycopg.Connection) -> date | None:
        return guards.reserve(conn, self.cap)

    def search(self, conn: psycopg.Connection, question: str, province: str | None) -> list[Hit]:
        return retrieve(conn, question, k=ANSWER_K, province=province)

    def refund(self, day: date) -> None:
        try:
            with connect(self.url, autocommit=True, connect_timeout=2) as conn:
                guards.refund(conn, day)
        except psycopg.Error as exc:  # best effort: a lost refund costs one place today
            logger.warning("refund failed: %s", type(exc).__name__)


AppSettings = Annotated[Settings, Depends(get_settings)]


def require_access_code(
    settings: AppSettings, x_access_code: Annotated[str | None, Header()] = None
) -> None:
    expected = settings.access_code
    if expected is None:
        raise ApiError(503, "not_configured", "The guide isn't set up yet.")
    if not guards.access_code_ok(x_access_code, expected.get_secret_value()):
        raise ApiError(401, "access_denied", "The access code is missing or wrong.")


def get_store(settings: AppSettings) -> Store:
    return Store(settings.database_url, settings.daily_question_cap)


def get_claude(settings: AppSettings) -> anthropic.Anthropic:
    key = settings.anthropic_api_key
    if key is None:
        raise ApiError(503, "not_configured", "The guide isn't set up yet.")
    return a.claude_client(key.get_secret_value())


@router.post("/answer", dependencies=[Depends(require_access_code)])
def answer(
    body: AnswerRequest,
    store: Annotated[Store, Depends(get_store)],
    claude: Annotated[anthropic.Anthropic, Depends(get_claude)],
    settings: AppSettings,
) -> AnswerResponse:
    start = time.perf_counter()
    day = None
    answered = False  # set once Claude has replied: from then on the question is spent
    try:
        with store.connection() as conn:  # closed before the Claude call
            day = store.reserve(conn)
            if day is None:
                raise ApiError(429, "daily_limit", "The daily demo limit is reached.")
            hits = store.search(conn, body.question, body.province)
        hits = [hit for hit in hits if a.is_wikivoyage(hit)]  # only cite what we can link to
        if not hits and body.province:  # narrowed to a province with nothing that matches
            return AnswerResponse(
                answer=f"The guide doesn't have anything on that in {body.province}. "
                "Try asking without narrowing it to one province.",
                citations=[],
                provinces=[],
                truncated=False,
            )
        if not hits:  # an unfiltered search always finds something in a loaded database
            raise RetrievalError("no chunks found")
        searched = time.perf_counter()
        history = [(x.question, x.answer) for x in body.history]
        message = a.ask_claude(
            claude, settings.answer_model, body.question, history, hits, a.today()
        )
        answered = True
        result = a.make_answer(message, hits)
    finally:
        if day is not None and not answered:
            store.refund(day)
    logger.info(
        "answer: in=%d out=%d search_ms=%d claude_ms=%d truncated=%s",
        result.input_tokens,
        result.output_tokens,
        (searched - start) * 1000,
        (time.perf_counter() - searched) * 1000,
        result.truncated,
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
    return AnswerResponse(
        answer=result.text,
        citations=citations,
        provinces=result.provinces,
        truncated=result.truncated,
    )
