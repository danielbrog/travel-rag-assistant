"""Names shared by ingest and retrieval: the provinces and territories, the listing types, and
the case- and accent-insensitive key used to match place names typed in any spelling.
"""

import unicodedata
from typing import Literal, get_args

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

ListingType = Literal["see", "do", "buy", "eat", "drink", "sleep", "go", "listing"]
LISTING_TYPES = frozenset(get_args(ListingType))


def fold(text: str) -> str:
    """Case- and accent-insensitive key: "Québec" and "quebec" both give "quebec"."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


_PROVINCE_BY_KEY = {fold(name): name for name in PROVINCES}


def province_named(text: str) -> str | None:
    """The stored spelling of the province or territory text names, in any case or accents."""
    return _PROVINCE_BY_KEY.get(fold(text.strip()))
