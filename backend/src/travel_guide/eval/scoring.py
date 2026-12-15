"""Scores for one retrieval run of the eval (docs/eval/retrieval.md). Pure: no database.

Each question is retrieved twice: at k=8, exactly as the app will call it (the official run: hit@1,
@3 and @8, MRR@8, the diff and R1), and at k=20 for diagnosis only (hit@20, MRR@20, and where a
missed article ranks). A chunk counts for an expected title when its article is that title or a
district of it ("Toronto/Yonge-Dundas" for "Toronto").
"""

from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from statistics import mean

from travel_guide.eval.questions import in_family

R1_SHARE = Fraction(4, 5)  # Daniel, 2026-12-14: hit@8 for at least 80% of scored questions
OFFICIAL_K = 8  # the chunks the app sends to Claude
DIAGNOSIS_K = 20


def r1_met(hits: int, n: int) -> bool:
    """Whether hits out of n questions reach the R1 share (exact: 25 of 31 passes, 24 doesn't)."""
    return n > 0 and hits >= R1_SHARE * n


def first_rank(expected: Sequence[str], titles: Sequence[str]) -> int | None:
    """The 1-based rank of the first chunk from an expected article, or None."""
    for rank, title in enumerate(titles, 1):
        if any(in_family(e, title) for e in expected):
            return rank
    return None


def family(title: str) -> str:
    """The article a district belongs to: "Toronto/Yonge-Dundas" -> "Toronto"."""
    return title.split("/", 1)[0]


@dataclass(frozen=True)
class Diff:
    """The articles in the official top 8, compared with the expected ones."""

    both: tuple[str, ...]  # expected titles with a chunk in the top 8
    added: tuple[str, ...]  # retrieved articles that match no expected title
    not_found: tuple[str, ...]  # expected titles with no chunk in the top 8


def diff(expected: Sequence[str], titles: Sequence[str]) -> Diff:
    found = [e for e in expected if any(in_family(e, t) for t in titles)]
    added = [t for t in titles if not any(in_family(e, t) for e in expected)]
    return Diff(
        tuple(found),
        tuple(dict.fromkeys(added)),
        tuple(e for e in expected if e not in found),
    )


@dataclass(frozen=True)
class Score:
    rank: int | None  # official run (k=8)
    rank20: int | None  # diagnosis run (k=20)
    diff: Diff
    best_ranks: dict[str, int | None]  # each expected title's first rank in the k=20 run
    distinct: int  # distinct articles in the official top 8
    distinct_families: int  # the same, districts counted with their city
    distinct20: int
    distinct20_families: int

    def hit(self, k: int) -> bool:
        rank = self.rank if k <= OFFICIAL_K else self.rank20
        return rank is not None and rank <= k


def score(expected: Sequence[str], titles: Sequence[str], titles20: Sequence[str]) -> Score:
    """Score one question from the article titles of its two runs, in rank order."""
    return Score(
        rank=first_rank(expected, titles),
        rank20=first_rank(expected, titles20),
        diff=diff(expected, titles),
        best_ranks={e: first_rank([e], titles20) for e in expected},
        distinct=len(set(titles)),
        distinct_families=len({family(t) for t in titles}),
        distinct20=len(set(titles20)),
        distinct20_families=len({family(t) for t in titles20}),
    )


@dataclass(frozen=True)
class Summary:
    n: int
    hits: dict[int, int]  # k -> questions with a hit at k
    mrr: float  # MRR@8: a first hit below rank 8 counts as 0
    mrr20: float
    distinct: float  # means over the questions
    distinct_families: float
    distinct20: float
    distinct20_families: float


def summarize(scores: Sequence[Score]) -> Summary:
    if not scores:
        return Summary(0, {k: 0 for k in (1, 3, 8, 20)}, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    return Summary(
        n=len(scores),
        hits={k: sum(s.hit(k) for s in scores) for k in (1, 3, 8, 20)},
        mrr=mean(1 / s.rank if s.rank else 0.0 for s in scores),
        mrr20=mean(1 / s.rank20 if s.rank20 else 0.0 for s in scores),
        distinct=mean(s.distinct for s in scores),
        distinct_families=mean(s.distinct_families for s in scores),
        distinct20=mean(s.distinct20 for s in scores),
        distinct20_families=mean(s.distinct20_families for s in scores),
    )
