"""Cut a parsed article into the chunks that are embedded and searched (ADR 0003, ADR 0013).

Text chunks: each section's prose, split at lines, then sentences, then token windows, packed
up to about 200 word pieces with about 30 of overlap inside the section. The embedded text
starts with a heading ("Halifax, Nova Scotia › Eat") so prose that never names its place or
topic is still found; the stored content is the bare text, since citations come from columns.

Listing chunks: one per listing, a readable paragraph. Contact details and check-in times are
stored for Claude to read but kept out of the embedded text, where they only add noise.

Pure functions: the token counter is passed in, so tests need no model.
"""

import re
from dataclasses import dataclass
from typing import Literal, Protocol

from travel_guide.ingest.models import Article, Listing

# Bump when any rule here changes: chunks from different rules must not mix (ingest_recipes).
CHUNKER_VERSION = "1"
TARGET_TOKENS = 200  # per text chunk, heading included
OVERLAP_TOKENS = 30
MIN_TEXT_TOKENS = 10  # shorter text chunks match their heading, not their content: dropped
MIN_BUDGET = 60  # content tokens per chunk however long a heading gets

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


class TokenCounter(Protocol):
    def token_spans(self, text: str) -> list[tuple[int, int]]: ...


@dataclass(frozen=True)
class Chunk:
    key: str  # unique and stable for the same input; see chunk_article
    kind: Literal["text", "listing"]
    section: str | None  # "Do › Winter sports"; None for the lead
    content: str  # what is stored and shown to Claude
    embed_text: str  # what is embedded
    listing_type: str | None = None
    listing_name: str | None = None
    lat: float | None = None
    lon: float | None = None


@dataclass(frozen=True)
class _Unit:
    text: str
    tokens: int
    sep: str  # joins it to the unit before: "\n" between lines, " " inside a line


def chunk_article(
    article: Article,
    counter: TokenCounter,
    target: int = TARGET_TOKENS,
    overlap: int = OVERLAP_TOKENS,
    min_tokens: int = MIN_TEXT_TOKENS,
) -> list[Chunk]:
    """Keys: "{title}#s{section index}#t{n}" for text, "#l{listing index}" for listings.
    The section's position, not its path, since a path can repeat (ADR 0012)."""
    chunks: list[Chunk] = []
    for i, section in enumerate(article.sections):
        label = " › ".join(section.path) or None
        heading = _heading(article, label)
        budget = max(MIN_BUDGET, target - len(counter.token_spans(heading)))
        for n, text in enumerate(_split(section.text, counter, budget, overlap, min_tokens)):
            chunks.append(
                Chunk(f"{article.title}#s{i}#t{n}", "text", label, text, f"{heading}\n{text}")
            )
        for j, listing in enumerate(section.listings):
            if chunk := _listing_chunk(article, f"{article.title}#s{i}#l{j}", label, listing):
                chunks.append(chunk)
    return chunks


def _province(article: Article) -> str | None:
    """The province, unless it is the article itself ("Nova Scotia, Nova Scotia")."""
    return article.province if article.province != article.title else None


def _heading(article: Article, label: str | None) -> str:
    place = ", ".join(p for p in (article.title, _province(article)) if p)
    return f"{place} › {label}" if label else place


def _split(
    text: str, counter: TokenCounter, budget: int, overlap: int, min_tokens: int
) -> list[str]:
    units = _units(text, counter, budget)
    groups: list[list[_Unit]] = []
    current: list[_Unit] = []
    size = 0
    for unit in units:
        if current and size + unit.tokens > budget:
            groups.append(current)
            # Start the next chunk with the last whole units of this one, up to `overlap`.
            current, size = [], 0
            for prev in reversed(groups[-1]):
                if size + prev.tokens > overlap or size + prev.tokens + unit.tokens > budget:
                    break
                current.insert(0, prev)
                size += prev.tokens
        current.append(unit)
        size += unit.tokens
    if current:
        groups.append(current)
    return [
        "".join(u.sep + u.text if k else u.text for k, u in enumerate(group))
        for group in groups
        if sum(u.tokens for u in group) >= min_tokens
    ]


def _units(text: str, counter: TokenCounter, budget: int) -> list[_Unit]:
    """Lines; a line over budget becomes sentences; a sentence over budget, token windows."""
    units = []
    for line in filter(None, (line.strip() for line in text.split("\n"))):
        sep = "\n"
        line_spans = counter.token_spans(line)
        pieces = [line] if len(line_spans) <= budget else _SENTENCE_END.split(line)
        for piece in pieces:
            spans = line_spans if piece is line else counter.token_spans(piece)
            if len(spans) <= budget:
                units.append(_Unit(piece, len(spans), sep))
            else:
                for start in range(0, len(spans), budget):
                    window = spans[start : start + budget]
                    units.append(_Unit(piece[window[0][0] : window[-1][1]], len(window), sep))
                    sep = " "
            sep = " "
    return units


def _sentence(text: str) -> str:
    return text if text.endswith((".", "!", "?")) else text + "."


def listing_core(item: Listing) -> list[str]:
    """The parts of a listing that describe it, beyond its name: embedded and stored."""
    parts = [
        f"Also known as {item.alt}" if item.alt else None,
        item.address,
        item.directions,
        f"Price: {item.price}" if item.price else None,
        f"Hours: {item.hours}" if item.hours else None,
        item.content,
    ]
    return [_sentence(p) for p in parts if p]


def _listing_chunk(article: Article, key: str, label: str | None, item: Listing) -> Chunk | None:
    core = listing_core(item)
    if not item.name and not core:
        return None
    place = ", ".join(
        p for p in (label or item.type.capitalize(), article.title, _province(article)) if p
    )
    head = f"{item.name} ({place})." if item.name else f"{place}."
    extra = [
        f"Check-in: {item.checkin}" if item.checkin else None,
        f"Check-out: {item.checkout}" if item.checkout else None,
        f"Phone: {item.phone}" if item.phone else None,
        f"Toll-free: {item.tollfree}" if item.tollfree else None,
        f"Website: {item.url}" if item.url else None,
    ]
    embed_text = " ".join([head, *core])
    content = " ".join([embed_text, *(_sentence(p) for p in extra if p)])
    has_point = item.lat is not None and item.lon is not None
    return Chunk(
        key,
        "listing",
        label,
        content,
        embed_text,
        listing_type=item.type,
        listing_name=item.name,
        lat=item.lat if has_point else None,
        lon=item.lon if has_point else None,
    )
