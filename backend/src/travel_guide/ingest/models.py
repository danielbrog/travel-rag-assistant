"""The parsed form of a Wikivoyage article: what parse writes and slice 4 chunks (ADR 0012).

data/processed/articles.jsonl holds one Article per line; read a line back with
Article.model_validate_json(line). Every scalar field of Article is a column of the `articles`
table. Section.path joined with " › " is the citation label; the lead section has path [].
All text is untrusted Wikivoyage data: keep it delimited in prompts.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

ListingType = Literal["see", "do", "buy", "eat", "drink", "sleep", "go", "listing"]
ArticleQuality = Literal["outline", "usable", "guide", "star"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Listing(_Model):
    type: ListingType
    name: str | None = None
    alt: str | None = None
    address: str | None = None
    directions: str | None = None
    phone: str | None = None
    tollfree: str | None = None
    url: str | None = None  # http(s) only
    hours: str | None = None
    price: str | None = None
    checkin: str | None = None
    checkout: str | None = None
    content: str | None = None
    lat: float | None = None
    lon: float | None = None


class Section(_Model):
    path: list[str]  # ["Do", "Winter sports"]; [] for the lead
    text: str  # one paragraph or list item per line; listings are not in it
    listings: list[Listing]


class Article(_Model):
    title: str
    source_url: str
    region_path: list[str]
    province: str | None
    article_type: str | None
    article_quality: ArticleQuality | None
    lat: float | None
    lon: float | None
    last_edited: datetime
    sections: list[Section]
