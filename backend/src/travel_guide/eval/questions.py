"""The eval's questions, loaded from questions.toml in this package (docs/eval/retrieval.md).

Each question names the articles a good answer should draw on, written from the data before any
retrieval run. A question is a hit when a chunk from one of them comes back; "Toronto" also
matches its district articles ("Toronto/Yonge-Dundas"). Ids stay stable: slice 9 reuses them.
"""

import re
import tomllib
from importlib.resources import files
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from travel_guide.retrieve import MAX_QUESTION_CHARS, MAX_REGION_CHARS, Near
from travel_guide.vocabulary import ListingType, province_named

MAX_EXPECTED = 8  # the 8 chunks the app sends; list only real answers, not up to the cap

Group = Literal["scored", "regression", "out_of_scope"]


class NearPoint(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    lat: float
    lon: float
    radius_km: float

    @model_validator(mode="after")
    def _in_range(self) -> "NearPoint":
        self.to_near()  # retrieve's own bounds
        return self

    def to_near(self) -> Near:
        return Near(self.lat, self.lon, self.radius_km)


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")
    question: str = Field(min_length=1, max_length=MAX_QUESTION_CHARS)
    group: Group
    category: str = Field(min_length=1)
    province: str | None = None
    region: str | None = Field(default=None, min_length=1, max_length=MAX_REGION_CHARS)
    listing_types: tuple[ListingType, ...] = ()
    near: NearPoint | None = None
    expect_titles: tuple[str, ...] = Field(default=(), max_length=MAX_EXPECTED)
    expect_listing: str | None = None  # regex on listing_name: the named place itself
    evidence: str | None = None  # regex each expected article must contain
    notes: str = ""

    @field_validator("province")
    @classmethod
    def _known_province(cls, value: str | None) -> str | None:
        if value is not None and province_named(value) != value:
            raise ValueError("province must be one of the 13 names, spelled as stored")
        return value

    @field_validator("expect_listing", "evidence")
    @classmethod
    def _valid_regex(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                re.compile(value)
            except re.error as exc:  # not a ValueError, so pydantic wouldn't catch it
                raise ValueError(f"not a valid regex: {exc}") from None
        return value

    @model_validator(mode="after")
    def _expectations_fit_group(self) -> "Question":
        if self.group == "out_of_scope":
            if self.expect_titles or self.expect_listing or self.evidence:
                raise ValueError("out-of-scope questions have no expectations")
        elif not (self.expect_titles and self.evidence):
            raise ValueError("scored and regression questions need expect_titles and evidence")
        if len(set(self.expect_titles)) != len(self.expect_titles):
            raise ValueError("expect_titles has a duplicate")
        return self

    def expects(self, title: str) -> bool:
        """Whether a chunk from this article counts as a hit (exact title or a district of it)."""
        return any(in_family(t, title) for t in self.expect_titles)

    @property
    def filters(self) -> dict:
        """The keyword arguments for retrieve()."""
        return {
            "province": self.province,
            "region": self.region,
            "listing_types": self.listing_types or None,
            "near": self.near.to_near() if self.near else None,
        }


def in_family(expected: str, title: str) -> bool:
    """Whether title is the expected article or one of its districts ("Toronto/Yonge-Dundas")."""
    return title == expected or title.startswith(expected + "/")


def load_questions(text: str | None = None) -> list[Question]:
    """The questions in questions.toml (or in text), checked; ids must be unique."""
    if text is None:
        text = (files("travel_guide.eval") / "questions.toml").read_text(encoding="utf-8")
    rows = tomllib.loads(text).get("question", [])
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("questions.toml: write each question as a [[question]] table")
    questions = [Question(**row) for row in rows]
    ids = [q.id for q in questions]
    if len(set(ids)) != len(ids):
        raise ValueError("question ids must be unique")
    return questions
