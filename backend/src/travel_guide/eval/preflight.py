"""Check the questions against the loaded database before any scoring run.

A typo in an expected title, a region the data doesn't use, or an article that never mentions
the topic would quietly turn into a "miss". This finds them first. Messages name only question
ids, titles and patterns from questions.toml, so they are safe to print.
"""

import re
from collections import defaultdict

import psycopg
from psycopg.rows import dict_row

from travel_guide.embeddings import DIMENSIONS, vector_literal
from travel_guide.eval.questions import Question, in_family
from travel_guide.retrieve import Filters, build_query, list_regions
from travel_guide.vocabulary import fold

# Any vector will do: the filter check only asks which articles pass, not how close they are.
_ANY_VECTOR = vector_literal([1.0] + [0.0] * (DIMENSIONS - 1))
_EVERY_ROW = 1_000_000


def check_questions(conn: psycopg.Connection, questions: list[Question]) -> list[str]:
    """Every problem found, as "id: message"; [] when all is well."""
    titles = [t for (t,) in conn.execute("SELECT title FROM articles").fetchall()]
    regions = list_regions(conn)
    problems = []
    for q in questions:
        names = tuple(r for r in regions if q.region is not None and fold(r) == fold(q.region))
        if q.region is not None and not names:
            problems.append(f"{q.id}: region {q.region!r} not in any region path")
        families = {t: [a for a in titles if in_family(t, a)] for t in q.expect_titles}
        for title, family in families.items():
            if not family:
                problems.append(f"{q.id}: no article titled {title!r}")
        found = [a for family in families.values() for a in family]
        if not found:
            continue
        texts, listings = _contents(conn, found)
        if q.evidence is not None:
            pattern = re.compile(q.evidence, re.IGNORECASE)
            for title, family in families.items():
                if family and not any(pattern.search(t) for a in family for t in texts[a]):
                    problems.append(f"{q.id}: {title!r} never matches evidence {q.evidence!r}")
        if q.province or names or q.listing_types or q.near:
            passing = _titles_passing(conn, q, names)
            for title, family in families.items():
                if family and not passing.intersection(family):
                    problems.append(f"{q.id}: {title!r} can't pass the question's filters")
        if q.expect_listing is not None:
            pattern = re.compile(q.expect_listing, re.IGNORECASE)
            if not any(pattern.search(name) for name in listings):
                problems.append(f"{q.id}: no listing matches {q.expect_listing!r}")
    return problems


def _contents(conn: psycopg.Connection, titles: list[str]) -> tuple[dict, list[str]]:
    """Chunk texts per article title, and the listing names among them."""
    rows = conn.execute(
        """SELECT a.title, c.content, c.listing_name FROM chunks c
        JOIN articles a ON a.id = c.article_id WHERE a.title = ANY(%s)""",
        (titles,),
    ).fetchall()
    texts = defaultdict(list)
    for title, content, _ in rows:
        texts[title].append(content)
    return texts, [name for _, _, name in rows if name]


def _titles_passing(conn: psycopg.Connection, q: Question, regions: tuple[str, ...]) -> set[str]:
    """The articles with at least one chunk that passes q's filters, using retrieve's own SQL."""
    filters = Filters(q.province, regions, q.listing_types, q.near.to_near() if q.near else None)
    sql, params = build_query(_ANY_VECTOR, filters, _EVERY_ROW, exact=True)
    with conn.cursor(row_factory=dict_row) as cur:
        return {row["article_title"] for row in cur.execute(sql, params)}
