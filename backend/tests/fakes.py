"""Test doubles for the answer route: hits, a fake Claude client and fake Anthropic errors."""

from datetime import UTC, datetime
from types import SimpleNamespace

import anthropic
import httpx

from travel_guide.retrieve import Hit

EDITED = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)


def hit(n: int, province: str | None = "Nova Scotia", **fields) -> Hit:
    values = dict(
        chunk_key=f"chunk-{n}",
        article_title=f"Article {n}",
        source_url=f"https://en.wikivoyage.org/wiki/Article_{n}",
        section="Eat",
        chunk_kind="text",
        listing_type=None,
        listing_name=None,
        content=f"Guide text number {n}.",
        similarity=0.5,
        last_edited=EDITED,
        province=province,
        region_path=["Canada"],
        article_type="city",
        article_quality="guide",
        lat=None,
        lon=None,
    )
    return Hit(**(values | fields))


def reply(text: str, stop_reason: str = "end_turn") -> SimpleNamespace:
    """A Messages API reply with one text block, shaped like the SDK's."""
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text)],
        stop_reason=stop_reason,
        usage=SimpleNamespace(input_tokens=3000, output_tokens=200),
    )


class FakeClaude:
    """Records each create() call; replies with `answer`, or raises it if it's an exception."""

    def __init__(self, answer: object = "Halifax has chowder [1].") -> None:
        self.answer = answer
        self.calls: list[dict] = []
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer if isinstance(self.answer, SimpleNamespace) else reply(self.answer)


_REQUEST = httpx.Request("POST", "https://api.anthropic.com/v1/messages")


def status_error(status: int) -> anthropic.APIStatusError:
    response = httpx.Response(status, request=_REQUEST)
    return anthropic.APIStatusError("refused", response=response, body=None)


def overloaded() -> anthropic.OverloadedError:
    """What the SDK raises for a 529 (it picks a class per status)."""
    response = httpx.Response(529, request=_REQUEST)
    return anthropic.OverloadedError("overloaded", response=response, body=None)


def connection_error() -> anthropic.APIConnectionError:
    return anthropic.APITimeoutError(request=_REQUEST)


def unreadable_reply() -> anthropic.APIResponseValidationError:
    """An SDK error that is neither a status nor a connection error."""
    return anthropic.APIResponseValidationError(
        response=httpx.Response(200, request=_REQUEST), body=None
    )
