"""Input checks, the SQL builder and the CLI's arguments; no database, no model."""

import math
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from travel_guide import retrieve as r
from travel_guide.retrieve import Filters, Hit, InvalidRequest, Near, build_query

SECRET = "my private question about Halifax"


class NoEmbedder:
    def embed(self, texts):
        raise AssertionError("validation should fail before embedding")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"question": "   "},
        {"question": SECRET + "x" * r.MAX_QUESTION_CHARS},
        {"k": 0},
        {"k": r.MAX_K + 1},
        {"k": True},
        {"k": 2.0},
        {"province": "Atlantis " + SECRET},
        {"region": "   "},
        {"region": "x" * (r.MAX_REGION_CHARS + 1)},
        {"listing_types": ["eat", "party"]},
    ],
)
def test_bad_input_is_refused_before_embedding_without_echoing_it(kwargs):
    args = {"question": SECRET} | kwargs
    question = args.pop("question")
    with pytest.raises(InvalidRequest) as caught:
        r.retrieve(None, question, embedder=NoEmbedder(), **args)
    assert SECRET not in str(caught.value)
    assert "Atlantis" not in str(caught.value)


@pytest.mark.parametrize(
    ("lat", "lon", "radius"),
    [(91, 0, 10), (0, -181, 10), (math.nan, 0, 10), (0, 0, 0), (0, 0, r.MAX_RADIUS_KM + 1)],
)
def test_near_checks_its_bounds(lat, lon, radius):
    with pytest.raises(InvalidRequest):
        Near(lat, lon, radius)


def test_near_defaults_its_radius():
    assert Near(44.6, -63.6).radius_km == r.DEFAULT_RADIUS_KM


def test_filters_are_false_only_when_empty():
    assert not Filters()
    assert Filters(listing_types=("eat",))
    assert Filters(near=Near(0, 0))


def test_no_filters_orders_by_the_bare_operator():
    sql, params = build_query("[1]", Filters(), 8)
    assert "WHERE" not in sql
    assert sql.rstrip().endswith("ORDER BY c.embedding <=> %(q)s::vector LIMIT %(k)s")
    assert params == {"q": "[1]", "k": 8}


def test_every_filter_is_a_parameter():
    hostile = "x'; DROP TABLE chunks;--"
    filters = Filters("Yukon", (hostile,), ("eat", "drink"), Near(60.7, -135.0, 25))
    sql, params = build_query("[1]", filters, 5)
    assert hostile not in sql and "Yukon" not in sql and "eat" not in sql
    assert "(a.province = %(province)s OR a.province IS NULL)" in sql
    assert "a.region_path && %(regions)s::text[]" in sql
    assert "c.listing_type = ANY(%(listing_types)s::text[])" in sql
    assert "<= %(radius_km)s" in sql and "AS distance_km" in sql
    assert params["regions"] == [hostile]
    assert params["listing_types"] == ["eat", "drink"]
    assert (params["lat"], params["lon"], params["radius_km"]) == (60.7, -135.0, 25)


def test_distance_only_with_near():
    sql, _ = build_query("[1]", Filters(province="Yukon"), 5)
    assert "distance_km" not in sql and "radians" not in sql


def test_exact_form_sorts_the_filtered_rows():
    sql, _ = build_query("[1]", Filters(province="Yukon"), 5, exact=True)
    assert sql.startswith("WITH f AS MATERIALIZED")
    assert sql.endswith("SELECT * FROM f ORDER BY similarity DESC LIMIT %(k)s")
    assert "ORDER BY c.embedding" not in sql


@pytest.mark.parametrize(
    "argv",
    [
        ["q", "--radius-km", "5"],  # radius without a point
        ["q", "--type", "party"],
        ["q", "--near", "44.6"],  # one number
    ],
)
def test_cli_rejects_bad_arguments(argv, capsys):
    with pytest.raises(SystemExit) as caught:
        r.main(argv)
    assert caught.value.code == 2


def test_cli_passes_the_arguments(monkeypatch, capsys):
    seen = {}

    class FakeConnection:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_retrieve(conn, question, **kwargs):
        seen.update(kwargs, question=question)
        return []

    monkeypatch.setattr(r, "connect", FakeConnection)
    monkeypatch.setattr(r, "retrieve", fake_retrieve)
    argv = ["chowder", "--province", "nova scotia", "--type", "eat", "--type", "drink"]
    argv += ["--near", "44.6", "-63.6", "--radius-km", "5", "-k", "3"]
    assert r.main(argv) == 0
    assert seen == {
        "question": "chowder",
        "k": 3,
        "province": "nova scotia",
        "region": None,
        "listing_types": ["eat", "drink"],
        "near": Near(44.6, -63.6, 5),
    }
    assert "no matching chunks" in capsys.readouterr().out


def test_cli_prints_a_fixed_message_on_bad_input(monkeypatch, capsys):
    monkeypatch.setattr(r, "connect", lambda: pytest.fail("should not connect"))
    assert r.main(["q", "--near", "95", "0"]) == 1
    assert "retrieve failed: InvalidRequest: near:" in capsys.readouterr().err


def hit(**overrides) -> Hit:
    fields = {
        "chunk_key": "Halifax#s3#l0",
        "article_title": "Halifax",
        "source_url": "https://en.wikivoyage.org/wiki/Halifax",
        "section": "Eat",
        "chunk_kind": "listing",
        "listing_type": "eat",
        "listing_name": "Chowder House",
        "content": "Chowder House (Eat, Halifax, Nova Scotia).  Seafood   chowder. " * 5,
        "similarity": 0.7123,
        "last_edited": datetime(2026, 11, 20, tzinfo=UTC),
        "province": "Nova Scotia",
        "region_path": ["Canada", "Nova Scotia", "Halifax"],
        "article_type": "city",
        "article_quality": "guide",
        "lat": 44.65,
        "lon": -63.57,
        "distance_km": 3.21,
    }
    return Hit(**fields | overrides)


def test_format_hit_shows_a_listing():
    head, text = r.format_hit(1, hit()).split("\n")
    assert head == " 1. 0.712  Halifax › Eat  [eat: Chowder House]  Nova Scotia  3.2 km"
    assert text.startswith("    Chowder House (Eat, Halifax, Nova Scotia). Seafood chowder.")
    assert len(text) == 4 + 150 and text.endswith("…")


def test_format_hit_shows_lead_text_of_a_national_page():
    fields = {"section": None, "chunk_kind": "text", "listing_type": None, "listing_name": None}
    fields |= {"province": None, "distance_km": None, "content": "Short."}
    assert r.format_hit(12, hit(**fields)) == "12. 0.712  Halifax  (national)\n    Short."


def test_search_steps_are_logged_as_they_finish_without_the_question(monkeypatch, caplog):
    clock = iter([0.0, 3.0, 3.25, 4.0])
    monkeypatch.setattr(r, "time", SimpleNamespace(perf_counter=lambda: next(clock)))

    class Embedder:  # the load line must be out before the embed runs
        def embed(self, texts):
            assert "search: load_ms=3000" in caplog.text
            return [[0.0] * 384]

    class Rows:
        def __init__(self, value):
            self.value = value

        def fetchone(self):
            return self.value

        def fetchall(self):
            return []

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, sql, params):
            return Rows(None)

    class Connection:  # the embed line must be out before the query runs
        def transaction(self):
            assert "search: embed_ms=250" in caplog.text
            return Cursor()

        def execute(self, sql):
            return Rows([[r.MODEL_NAME]])

        def cursor(self, row_factory):
            return Cursor()

    monkeypatch.setattr(r, "get_embedder", Embedder)
    with caplog.at_level("INFO", logger="travel_guide.retrieve"):
        assert r.retrieve(Connection(), SECRET) == []
    assert "search: query_ms=750" in caplog.text
    assert SECRET not in caplog.text
