"""Region paths from Wikivoyage's {{IsPartOf}} chains, and the province each path falls in.

Every article names its parent with {{IsPartOf|Parent}}; following parents up gives a path such as
Canada > Atlantic Canada > Nova Scotia > Halifax. Rules (ADR 0011): the first IsPartOf wins,
HTML comments are ignored, redirects are followed, and a chain counts only if it reaches Canada.
"""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field

from travel_guide.ingest.dump import Page

CANADA = "Canada"
PROVINCES = (
    "Alberta",
    "British Columbia",
    "Manitoba",
    "New Brunswick",
    "Newfoundland and Labrador",
    "Northwest Territories",
    "Nova Scotia",
    "Nunavut",
    "Ontario",
    "Prince Edward Island",
    "Quebec",
    "Saskatchewan",
    "Yukon",
)
MAX_REDIRECT_HOPS = 5
MAX_DEPTH = 12

_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_IS_PART_OF = re.compile(r"\{\{\s*ispartof\s*\|\s*(?:1\s*=\s*)?([^|}]+)", re.IGNORECASE)


def fold(text: str) -> str:
    """Case- and accent-insensitive key: "Québec" and "quebec" both give "quebec"."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


_PROVINCE_BY_KEY = {fold(name): name for name in PROVINCES}


def normalize_title(title: str) -> str:
    """MediaWiki-style title: no #anchor, underscores as spaces, single spaces, first letter up."""
    title = title.split("#", 1)[0].replace("_", " ")
    title = " ".join(title.split()).rstrip("/").strip()
    return title[:1].upper() + title[1:]


def parent_of(wikitext: str) -> str | None:
    """The first {{IsPartOf}} target outside HTML comments, or None."""
    match = _IS_PART_OF.search(_COMMENT.sub("", wikitext))
    return (normalize_title(match.group(1)) or None) if match else None


@dataclass
class RegionIndex:
    articles: set[str] = field(default_factory=set)  # main-namespace, non-redirect titles
    parents: dict[str, str] = field(default_factory=dict)  # article -> IsPartOf target
    redirects: dict[str, str] = field(default_factory=dict)  # redirect title -> target

    def add(self, page: Page) -> None:
        title = normalize_title(page.title)
        if page.redirect is not None:
            self.redirects[title] = normalize_title(page.redirect)
            return
        self.articles.add(title)
        if parent := parent_of(page.text):
            self.parents[title] = parent

    def canonical(self, title: str) -> str | None:
        """Follow redirects; None for a redirect loop or a chain longer than MAX_REDIRECT_HOPS."""
        for _ in range(MAX_REDIRECT_HOPS + 1):
            if title not in self.redirects:
                return title
            title = self.redirects[title]
        return None

    def region_path(self, title: str) -> list[str] | None:
        """[Canada, ..., title] when the IsPartOf chain reaches Canada, else None."""
        chain: list[str] = []
        current = self.canonical(normalize_title(title))
        while current is not None and current not in chain and len(chain) <= MAX_DEPTH:
            chain.append(current)
            if current == CANADA:
                return chain[::-1]
            parent = self.parents.get(current)
            current = self.canonical(parent) if parent is not None else None
        return None


def build_index(pages: Iterable[Page]) -> RegionIndex:
    index = RegionIndex()
    for page in pages:
        index.add(page)
    return index


def province_of(region_path: list[str]) -> str | None:
    """The first element after Canada that is a province or territory; None for Canada itself,
    super-regions (Atlantic Canada, Prairies, Northern Canada) and national pages."""
    for title in region_path[1:]:
        if (province := _PROVINCE_BY_KEY.get(fold(title))) is not None:
            return province
    return None
