"""check_questions() against a small seeded travel_test database (rolled back after each test)."""

import contextlib
from types import SimpleNamespace

import pytest
from dbtest import DEFAULT_TEST_URL

from travel_guide.embeddings import MODEL_NAME
from travel_guide.eval import check
from travel_guide.eval.preflight import check_questions
from travel_guide.eval.questions import Question

pytestmark = pytest.mark.db

VECTOR = str([1.0] + [0.0] * 383)


def add_article(conn, title, path) -> int:
    return conn.execute(
        "INSERT INTO articles (title, source_url, region_path, province, last_edited)"
        " VALUES (%s, 'https://en.wikivoyage.org/', %s, 'Ontario', now()) RETURNING id",
        (title, path),
    ).fetchone()[0]


def add_chunk(conn, article, key, content, listing_name=None) -> None:
    conn.execute(
        "INSERT INTO chunks (chunk_key, article_id, recipe_id, chunk_kind, listing_type,"
        " listing_name, content, embedding) VALUES (%s, %s, (SELECT max(id) FROM ingest_recipes),"
        " %s, %s, %s, %s, %s::vector)",
        (key, article, "listing" if listing_name else "text", listing_name and "eat")
        + (listing_name, content, VECTOR),
    )


@pytest.fixture
def db(conn):
    conn.execute("INSERT INTO ingest_recipes (embedding_model, chunker_version) VALUES ('m', '1')")
    toronto = add_article(conn, "Toronto", ["Canada", "Ontario", "Toronto"])
    district = add_article(conn, "Toronto/Chinatown", ["Canada", "Ontario", "Toronto", "Chinatown"])
    add_chunk(conn, toronto, "toronto", "Canada's largest city.")
    add_chunk(conn, district, "rol-san", "Rol San. Dim sum all day.", "Rol San")
    return conn


def question(**change) -> Question:
    base = {
        "id": "dim-sum",
        "question": "good dim sum",
        "group": "scored",
        "category": "filtered",
        "region": "toronto",
        "expect_titles": ["Toronto"],
        "expect_listing": "Rol San",
        "evidence": "dim sum",
    }
    return Question(**(base | change))


def test_a_good_question_has_no_problems(db):
    # The evidence and the listing are in a district: "Toronto" covers it.
    assert check_questions(db, [question()]) == []


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"region": "Torontoo"}, "dim-sum: region 'Torontoo' not in any region path"),
        ({"expect_titles": ["Toronto", "Halifax"]}, "dim-sum: no article titled 'Halifax'"),
        ({"evidence": "poutine"}, "dim-sum: 'Toronto' never matches evidence 'poutine'"),
        ({"expect_listing": "Lee Garden"}, "dim-sum: no listing matches 'Lee Garden'"),
    ],
)
def test_each_problem_is_reported(db, change, problem):
    assert check_questions(db, [question(**change)]) == [problem]


def test_evidence_must_be_in_every_expected_article(db):
    ottawa = add_article(db, "Ottawa", ["Canada", "Ontario", "Ottawa"])
    add_chunk(db, ottawa, "ottawa", "Canada's capital.")
    problems = check_questions(db, [question(expect_titles=["Toronto", "Ottawa"], region=None)])
    assert problems == ["dim-sum: 'Ottawa' never matches evidence 'dim sum'"]


def test_an_expected_article_must_pass_the_questions_filters(db):
    # Toronto's only chunk is prose; Chinatown's is an eat listing. Only Chinatown passes "eat".
    assert check_questions(db, [question(listing_types=["eat"])]) == []
    problems = check_questions(
        db, [question(expect_titles=["Toronto/Chinatown"], listing_types=["sleep"])]
    )
    assert problems == ["dim-sum: 'Toronto/Chinatown' can't pass the question's filters"]
    far = {
        "lat": 49.28,
        "lon": -123.12,
        "radius_km": 10,
    }  # Vancouver; the seeded rows have no point
    assert check_questions(db, [question(near=far)]) == [
        "dim-sum: 'Toronto' can't pass the question's filters"
    ]


@pytest.fixture
def run_check(db, monkeypatch, capsys):
    """Run check.main() on the seeded database with these questions: (exit code, output)."""

    def run(questions):
        monkeypatch.setattr(check, "connect", lambda: contextlib.nullcontext(db))
        monkeypatch.setattr(check, "load_questions", lambda: questions)
        monkeypatch.setattr(
            check, "get_settings", lambda: SimpleNamespace(database_url=DEFAULT_TEST_URL)
        )
        code = check.main()
        return code, capsys.readouterr().out

    return run


def test_check_passes_on_good_questions(db, run_check):
    db.execute("UPDATE ingest_recipes SET embedding_model = %s", (MODEL_NAME,))
    code, out = run_check([question()])
    assert code == 0
    assert "database: local" in out
    assert out.endswith("all questions check out\n")


def test_check_fails_on_a_problem_or_another_model(db, run_check):
    code, out = run_check([question(expect_titles=["Halifax"])])
    assert code == 1
    assert f"database: expected one ingest recipe, built with {MODEL_NAME}" in out
    assert "dim-sum: no article titled 'Halifax'" in out
    assert out.endswith("2 problems\n")
