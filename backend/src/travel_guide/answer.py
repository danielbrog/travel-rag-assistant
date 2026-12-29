"""Answer a question from retrieved chunks with one Claude call (ADR 0015, 0016).

The chunks, the earlier exchanges, the running summary and the question go to Claude as
delimited data; Claude cites the chunks it used as [n] markers, and ends its reply with an
updated summary and, when unsure what the visitor means, a suggested question, in tags the
backend strips before anything else. The backend keeps only markers that name a chunk it sent,
renumbers them, and builds every citation from its own rows, so no link or title in an answer
ever comes from model text. Nothing here logs question or answer text (ADR 0009).
"""

import re
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from functools import lru_cache
from zoneinfo import ZoneInfo

import anthropic
import httpx2
from anthropic.lib.credentials import WorkloadIdentityCredentials, WorkloadIdentityError

from travel_guide import aws
from travel_guide.config import Federation
from travel_guide.limits import (
    CLAUDE_TIMEOUT_S,
    EXCHANGE_CONNECT_S,
    EXCHANGE_READ_S,
    EXCHANGE_WRITE_S,
    MIN_CLAUDE_S,
    MODELS_CONNECT_S,
    MODELS_READ_S,
    MODELS_WRITE_S,
    REQUEST_BUDGET_S,
    SIGNIN_RESERVE_S,
)
from travel_guide.prompt import SUGGEST_TAG, SUGGESTION_MAX_CHARS, SUMMARY_TAG, SYSTEM_PROMPT
from travel_guide.retrieve import Hit

MAX_TOKENS = 900  # about 500-600 words: answers aim for under 250, then the summary tags
# The time limits and how they add up to 30 s are in limits.py. The SDK's own exchange timeout
# is 30 s and our Claude timeout doesn't cover it, so the exchange gets its own.
EXCHANGE_TIMEOUT = httpx2.Timeout(
    connect=EXCHANGE_CONNECT_S,
    write=EXCHANGE_WRITE_S,
    read=EXCHANGE_READ_S,
    pool=EXCHANGE_CONNECT_S,
)
# POST /api/warmdb's sign-in request (limits.LATEST_SIGNIN_S says when it may start).
MODELS_TIMEOUT = httpx2.Timeout(
    connect=MODELS_CONNECT_S,
    write=MODELS_WRITE_S,
    read=MODELS_READ_S,
    pool=MODELS_CONNECT_S,
)
HISTORY_ANSWER_CHARS = 4000  # each earlier answer is cut to this before it is sent
QUOTE_CHARS = 300
WIKIVOYAGE = "https://en.wikivoyage.org/"
TIMEZONE = ZoneInfo("America/Toronto")  # "this weekend" as most visitors' calendars see it
SUMMARY_MAX_CHARS = 1000  # accepted from the browser, and kept from Claude


class AnswerError(RuntimeError):
    """Claude couldn't answer. Messages are fixed text with at most a status code."""


class ClaudeUnavailable(AnswerError):
    """Unreachable, timed out, rate-limited, overloaded or out of credit: worth retrying later."""


class ClaudeFailed(AnswerError):
    """A fault on our side (bad key, unknown model, empty reply): retrying won't help."""


@dataclass(frozen=True)
class Answer:
    text: str  # sanitized; [n] markers number `cited` from 1
    cited: list[Hit]
    provinces: list[str]
    truncated: bool
    input_tokens: int
    output_tokens: int
    summary: str | None = None  # None: keep the one the browser sent
    suggested_question: str | None = None


@lru_cache(maxsize=1)
def claude_client(api_key: str) -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=api_key, timeout=CLAUDE_TIMEOUT_S, max_retries=0)


def federation_credentials(
    fed: Federation, region: str, http_client: httpx2.Client | None = None
) -> WorkloadIdentityCredentials:
    """Sign-in with the Lambda's AWS identity: STS gives a token for its role, the SDK exchanges
    it for a short-lived Claude token and renews it before it expires."""
    return WorkloadIdentityCredentials(
        identity_token_provider=lambda: aws.identity_token(region),
        federation_rule_id=fed.rule_id,
        organization_id=fed.organization_id,
        service_account_id=fed.service_account_id,
        workspace_id=fed.workspace_id,
        http_client=http_client or anthropic.DefaultHttpxClient(timeout=EXCHANGE_TIMEOUT),
    )


@lru_cache(maxsize=1)
def federated_claude_client(fed: Federation, region: str) -> anthropic.Anthropic:
    return anthropic.Anthropic(
        credentials=federation_credentials(fed, region),
        timeout=CLAUDE_TIMEOUT_S,
        max_retries=0,
    )


def claude_timeout(elapsed: float, federated: bool) -> float | None:
    """Claude's timeout for a request that has run `elapsed` seconds, or None if too little time
    is left to call Claude at all (the route then refunds and answers 503)."""
    left = REQUEST_BUDGET_S - elapsed - (SIGNIN_RESERVE_S if federated else 0.0)
    return None if left < MIN_CLAUDE_S else min(CLAUDE_TIMEOUT_S, left)


def today() -> date:
    return datetime.now(TIMEZONE).date()


# A citation marker: [3] or [1, 3]. One or two digits, so a year such as [2026] is left alone.
MARKER = re.compile(r"\[(\d{1,2}(?:\s*,\s*\d{1,2})*)\]")


def _escape(text: str) -> str:
    """Keep inserted text from opening or closing a tag of the prompt's layout."""
    return text.replace("<", "&lt;").replace(">", "&gt;")


def _neutral(text: str) -> str:
    """[3] in guide or visitor text becomes (3), so it can't pose as a citation."""
    return MARKER.sub(lambda m: f"({m.group(1)})", text)


def _source_title(hit: Hit) -> str:
    where = ", ".join(x for x in (hit.article_type, hit.province) if x)
    title = " › ".join(x for x in (hit.article_title, hit.section) if x)
    return f"{title} [{where}]" if where else title


def build_user_message(
    question: str,
    history: Sequence[tuple[str, str]],
    hits: Sequence[Hit],
    day: date,
    summary: str = "",
    suggested: str | None = None,
) -> str:
    """Today, the summary, the earlier exchanges, the last suggestion, the numbered sources, and
    the question last. The summary and suggestion are visitor input like the rest."""
    exchanges = "".join(
        f"<exchange><q>{_escape(_neutral(q))}</q>"
        f"<a>{_escape(MARKER.sub('', a)[:HISTORY_ANSWER_CHARS])}</a></exchange>"
        for q, a in history
    )
    sources = "".join(
        f'<source id="{i}"><title>{_escape(_source_title(hit))}</title>'
        f"<content>{_escape(_neutral(hit.content))}</content></source>\n"
        for i, hit in enumerate(hits, start=1)
    )
    notes = (
        f"<summary>{_escape(_neutral(summary[:SUMMARY_MAX_CHARS]))}</summary>\n" if summary else ""
    )
    after = ""
    if suggested:
        after = f"<suggested_question>{_escape(_neutral(suggested[:SUGGESTION_MAX_CHARS]))}"
        after += "</suggested_question>\n"
    return (
        f"<today>{day:%A %Y-%m-%d}</today>\n{notes}<history>{exchanges}</history>\n{after}"
        f"<sources>\n{sources}</sources>\n<question>{_escape(_neutral(question))}</question>"
    )


def ask_claude(
    client: anthropic.Anthropic,
    model: str,
    question: str,
    history: Sequence[tuple[str, str]],
    hits: Sequence[Hit],
    day: date,
    summary: str = "",
    suggested: str | None = None,
    timeout: float = CLAUDE_TIMEOUT_S,
) -> anthropic.types.Message:
    """One Claude call: thinking off, low effort, fixed max_tokens. Returns the raw message."""
    with _claude_errors():
        return client.messages.create(
            timeout=timeout,
            model=model,
            max_tokens=MAX_TOKENS,
            system=SYSTEM_PROMPT,
            messages=[
                {
                    "role": "user",
                    "content": build_user_message(question, history, hits, day, summary, suggested),
                }
            ],
            thinking={"type": "disabled"},
            output_config={"effort": "low"},
        )


def sign_in(client: anthropic.Anthropic) -> None:
    """Sign in ahead of a question: one Models list request, so the client fetches its Claude
    token as a question would (renewed only by a later request). Never sends a message."""
    with _claude_errors():
        client.models.list(limit=1, timeout=MODELS_TIMEOUT)


@contextmanager
def _claude_errors() -> Iterator[None]:
    """The SDK's errors as ours, the same for a question and a sign-in."""
    try:
        yield
    except anthropic.APIConnectionError as exc:  # includes timeouts
        raise ClaudeUnavailable("Claude API unreachable") from exc
    except anthropic.APIStatusError as exc:
        # 400 also covers an exhausted credit balance or spend limit (checked 2026-12-15).
        if exc.status_code in (400, 402, 429, 529) or exc.status_code >= 500:
            raise ClaudeUnavailable(f"Claude API status {exc.status_code}") from exc
        raise ClaudeFailed(f"Claude API status {exc.status_code}") from exc
    except anthropic.APIError as exc:  # anything else from the SDK, e.g. an unreadable reply
        raise ClaudeFailed("Claude API error") from exc
    except WorkloadIdentityError as exc:  # the federation exchange refused or failed
        if exc.status_code is not None and (exc.status_code == 429 or exc.status_code >= 500):
            raise ClaudeUnavailable(f"Claude sign-in status {exc.status_code}") from exc
        raise ClaudeFailed(f"Claude sign-in status {exc.status_code}") from exc  # a setup fault
    except anthropic.AnthropicError as exc:  # CredentialsError: AWS refused the identity token
        raise ClaudeFailed("Claude sign-in failed") from exc


def make_answer(
    message: anthropic.types.Message, hits: Sequence[Hit], *, followup: bool = False
) -> Answer:
    """Turn Claude's reply into a sanitized answer whose citations come from our own hits."""
    text = "".join(block.text for block in message.content if block.type == "text")
    body, summary, suggestion, tagged = split_tags(text)
    if not body.strip():
        raise ClaudeFailed("Claude returned no text")
    text, cited = cite(sanitize(body), hits)
    return Answer(
        text=text,
        cited=cited,
        provinces=provinces(cited, hits, followup=followup),
        # Cut off inside the tags, the visible answer is complete; only that turn's notes are lost.
        truncated=message.stop_reason == "max_tokens" and not tagged,
        input_tokens=message.usage.input_tokens,
        output_tokens=message.usage.output_tokens,
        summary=_clean_summary(summary),
        suggested_question=_clean_suggestion(suggestion),
    )


_NAMES = f"{SUMMARY_TAG}|{SUGGEST_TAG}"
_ANY_TAG = re.compile(rf"<\s*/?\s*(?:{_NAMES})\b[^>]*>", re.IGNORECASE)
# A reply cut off at max_tokens inside a tag ends with the start of one: "<summ", "</sugg", "<".
_PREFIXES = "|".join(
    re.escape(name[:i]) for name in (SUMMARY_TAG, SUGGEST_TAG) for i in range(len(name), 0, -1)
)
_PARTIAL_TAG = re.compile(rf"<\s*/?\s*(?:{_PREFIXES})?$", re.IGNORECASE)
# A tag the patterns above missed: summary_update anywhere; "suggest" only after "<" or before ">",
# since "I suggest checking" and "suggest/recommend" are ordinary prose.
_LEFTOVER = re.compile(
    rf"{SUMMARY_TAG}|<\s*/?\s*{SUGGEST_TAG}\b|\b{SUGGEST_TAG}\s*>", re.IGNORECASE
)


def _pair(name: str) -> re.Pattern:
    return re.compile(rf"<\s*{name}\b[^>]*>(.*?)<\s*/\s*{name}\s*>", re.IGNORECASE | re.DOTALL)


_PAIRS = {name: _pair(name) for name in (SUMMARY_TAG, SUGGEST_TAG)}


def split_tags(text: str) -> tuple[str, str | None, str | None, bool]:
    """Split the reply into (answer, summary, suggestion, whether any tag began).

    The last complete pair of each tag wins. Anything from a lone or half-written tag onwards is
    cut, so no tag text ever shows in the answer. Runs before sanitize(), which would remove the
    tag markup but keep its contents.
    """
    found = {name: pattern.findall(text) for name, pattern in _PAIRS.items()}
    body = text
    for pattern in _PAIRS.values():
        body = pattern.sub("", body)
    tagged = any(found.values())
    for pattern in (_ANY_TAG, _LEFTOVER):
        if match := pattern.search(body):
            body, tagged = body[: match.start()], True
    if match := _PARTIAL_TAG.search(body.rstrip()):
        body, tagged = body.rstrip()[: match.start()], True
    summary = found[SUMMARY_TAG][-1] if found[SUMMARY_TAG] else None
    suggestion = found[SUGGEST_TAG][-1] if found[SUGGEST_TAG] else None
    return body.rstrip(), summary, suggestion, tagged


def _flat(text: str) -> str:
    return " ".join(text.split())


def _clean_summary(text: str | None) -> str | None:
    """Sanitized, one line, cut at a word to SUMMARY_MAX_CHARS. Empty counts as missing."""
    text = _flat(MARKER.sub("", sanitize(text or "")))
    if len(text) > SUMMARY_MAX_CHARS:
        text = text[: SUMMARY_MAX_CHARS + 1].rsplit(" ", 1)[0][
            :SUMMARY_MAX_CHARS
        ]  # no space: hard cut
    return text or None


def _clean_suggestion(text: str | None) -> str | None:
    """Kept only as written: a suggestion sanitize() would change, or a long one, is dropped."""
    text = _flat(text or "")
    if not text or len(text) > SUGGESTION_MAX_CHARS or MARKER.search(text):
        return None
    return text if _flat(sanitize(text)) == text else None


_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
# A reference definition such as "[1]: https://..."; "[Note]: text" is left alone.
_REFERENCE = re.compile(r"^[ \t]*\[[^\]]+\]:[ \t]*(?:<|https?://|www\.).*$", re.MULTILINE | re.I)
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
# Stops at brackets and spaces, and never ends on punctuation: "(see https://x.ca)." keeps ")."
_URL = re.compile(r"(?:https?://|www\.)[^\s\[\]()<>]*[^\s\[\]()<>.,;:!?'\"]", re.IGNORECASE)
_TAG = re.compile(r"</?[a-zA-Z][^>]*>")  # also <https://...> autolinks


_DROPPED = "\x00"  # stands in for removed text until the spacing around it is fixed


def sanitize(text: str) -> str:
    """Remove images, links (keeping their words), URL reference lines, URLs and anything shaped
    like an HTML tag (so "a<b c>" loses "<b c>"); keep [n] markers and the rest of the text.

    The prompt forbids them, but an injected chunk could still talk the model into writing one.
    The app links only to the citations it builds itself (ADR 0015).
    """
    text = _IMAGE.sub(_DROPPED, text.replace(_DROPPED, ""))
    text = _REFERENCE.sub("", text)
    # A link labelled with a number keeps the number as a marker; others keep their words.
    text = _LINK.sub(lambda m: f"[{m[1]}]" if MARKER.fullmatch(f"[{m[1]}]") else m[1], text)
    text = _URL.sub(_DROPPED, _TAG.sub(_DROPPED, text))
    return re.sub(r"[ \t]+$", "", _close_gaps(text), flags=re.MULTILINE).strip()


def _close_gaps(text: str) -> str:
    """Remove the placeholders for dropped text: "(see X)" becomes "(see)", "(X)" goes, no gap
    is left before punctuation or a line end, and one space elsewhere."""
    text = re.sub(rf"\(\s*{_DROPPED}+\s*\)", _DROPPED, text)
    text = re.sub(rf"[ \t]*{_DROPPED}+(?=[.,;:!?)]|$)", "", text, flags=re.MULTILINE)
    return re.sub(rf"[ \t]*{_DROPPED}+[ \t]*", " ", text)


def cite(text: str, hits: Sequence[Hit]) -> tuple[str, list[Hit]]:
    """Keep markers that name a hit, renumber them by first use, drop the rest.

    [1, 3] becomes [1][3]; a marker repeated right after itself is kept once.
    """
    order: dict[int, int] = {}  # hit id as sent (1..len(hits)) -> number shown

    def renumber(match: re.Match) -> str:
        shown = []
        for part in match.group(1).split(","):
            sent = int(part)
            if 1 <= sent <= len(hits):
                shown.append(order.setdefault(sent, len(order) + 1))
        return "".join(f"[{n}]" for n in dict.fromkeys(shown)) or _DROPPED

    text = MARKER.sub(renumber, text)
    text = re.sub(r"(\[\d+\])(?:\s*\1)+", r"\1", text)
    return _close_gaps(text), [hits[sent - 1] for sent in order]


def provinces(cited: Sequence[Hit], hits: Sequence[Hit], *, followup: bool = False) -> list[str]:
    """Provinces for narrowing: the cited ones if there are two or more, else all retrieved.

    A follow-up's chunks include earlier topics, so there only cited provinces count.
    """
    named = list(dict.fromkeys(h.province for h in cited if h.province))
    if len(named) >= 2 or followup:
        return named if len(named) >= 2 else []
    return list(dict.fromkeys(h.province for h in hits if h.province))


def quote(hit: Hit) -> str:
    """The start of the cited chunk: an excerpt from the cited section, not the exact sentence."""
    text = " ".join(hit.content.split())
    return text if len(text) <= QUOTE_CHARS else text[: QUOTE_CHARS - 1].rstrip() + "…"


def is_wikivoyage(hit: Hit) -> bool:
    """Whether the chunk's source link points at English Wikivoyage, the only links we show."""
    return hit.source_url.startswith(WIKIVOYAGE)
