"""The retrieval eval run on a small seeded travel_test database (rolled back after each test)."""

import contextlib
import tomllib
from types import SimpleNamespace

import numpy as np
import pytest
from dbtest import DEFAULT_TEST_URL

from travel_guide import retrieve as retrieve_module
from travel_guide.embeddings import MODEL_NAME
from travel_guide.eval import check, retrieval
from travel_guide.eval.questions import Question

pytestmark = pytest.mark.db


def vec(*head: float) -> list[float]:
    return list(head) + [0.0] * (384 - len(head))


class Fixed:
    """A fake embedder that answers every text with the same vector."""

    def embed(self, texts):
        return np.stack([np.array(vec(1.0, 0.0), dtype=np.float32) for _ in texts])


def add_article(conn, title, province) -> int:
    return conn.execute(
        "INSERT INTO articles (title, source_url, region_path, province, last_edited)"
        " VALUES (%s, 'https://en.wikivoyage.org/', %s, %s, now()) RETURNING id",
        (title, ["Canada", province or "Prairies", title], province),
    ).fetchone()[0]


def add_chunk(conn, article, key, embedding, listing_type=None) -> None:
    conn.execute(
        "INSERT INTO chunks (chunk_key, article_id, recipe_id, chunk_kind, listing_type,"
        " listing_name, content, embedding) VALUES (%s, %s, (SELECT max(id) FROM ingest_recipes),"
        " %s, %s, %s, 'Dim sum and hikes.', %s::vector)",
        (key, article, "listing" if listing_type else "text", listing_type, listing_type and key)
        + (str(embedding),),
    )


@pytest.fixture
def db(conn):
    """Nearest to the question first: Toronto, Prairies (no province), Halifax, Ottawa."""
    conn.execute(
        "INSERT INTO ingest_recipes (embedding_model, chunker_version) VALUES (%s, '1')",
        (MODEL_NAME,),
    )
    toronto = add_article(conn, "Toronto", "Ontario")
    prairies = add_article(conn, "Prairies", None)
    halifax = add_article(conn, "Halifax", "Nova Scotia")
    ottawa = add_article(conn, "Ottawa", "Ontario")
    add_chunk(conn, toronto, "toronto", vec(1.0, 0.0), "eat")
    add_chunk(conn, prairies, "prairies", vec(0.9, 0.1))
    add_chunk(conn, halifax, "halifax", vec(0.8, 0.2), "eat")
    add_chunk(conn, ottawa, "ottawa", vec(0.7, 0.3))
    return conn


def question(**change) -> Question:
    base = {
        "id": "q",
        "question": "good dim sum",
        "group": "scored",
        "category": "x",
        "expect_titles": ["Halifax"],
        "evidence": "dim sum",
    }
    return Question(**(base | change))


def test_each_question_runs_with_its_own_filters_at_both_depths(db):
    questions = [question(), question(id="eat-ontario", province="Ontario", listing_types=["eat"])]
    plain, filtered = retrieval.run(db, questions, embedder=Fixed())
    assert [h.article_title for h in plain.hits] == ["Toronto", "Prairies", "Halifax", "Ottawa"]
    assert plain.score.rank == 3 and plain.seconds >= 0
    assert [h.article_title for h in filtered.hits] == ["Toronto"]  # Ontario + eat only
    assert [h.article_title for h in filtered.hits20] == ["Toronto"]


def test_main_prints_the_run_and_writes_the_review_file(db, monkeypatch, capsys, tmp_path):
    questions = [
        question(),
        question(id="miss", expect_titles=["Ottawa"], group="regression"),
        Question(id="out-nyc", question="New York?", group="out_of_scope", category="out"),
    ]
    for module in (check, retrieval):
        monkeypatch.setattr(module, "connect", lambda: contextlib.nullcontext(db))
        monkeypatch.setattr(module, "load_questions", lambda: questions)
    monkeypatch.setattr(
        check, "get_settings", lambda: SimpleNamespace(database_url=DEFAULT_TEST_URL)
    )
    monkeypatch.setattr(retrieve_module, "get_embedder", Fixed)
    review = tmp_path / "review.toml"

    assert retrieval.main(["--review", str(review)]) == 0
    out = capsys.readouterr().out
    assert "all questions check out" in out
    assert "q  rank 3  (4 chunks" in out
    assert "R1: 1 of 1 scored questions hit at 8 (100%): met" in out
    assert "regression (1): hit@1 0, hit@3 0, hit@8 1" in out
    assert "  out-nyc: 1.000" in out
    reviewed = tomllib.loads(review.read_text(encoding="utf-8"))["question"]
    assert [q["id"] for q in reviewed] == ["q", "miss"]
    assert reviewed[0]["added_titles"] == ["Toronto", "Prairies", "Ottawa"]

    report = tmp_path / "out" / "eval-run.txt"
    assert retrieval.main(["--review", str(review), "--output", str(report)]) == 0
    assert capsys.readouterr().out == f"report: {report}\n"
    text = report.read_text(encoding="utf-8")
    assert text.startswith("questions: 3")  # check's header is in the file too
    assert "q  rank 3" in text and "R1: 1 of 1" in text
