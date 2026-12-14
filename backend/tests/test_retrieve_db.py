"""retrieve() against a small seeded travel_test database (rolled back after each test)."""

from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest

from travel_guide import retrieve as r
from travel_guide.embeddings import MODEL_NAME, get_embedder
from travel_guide.ingest.chunk import chunk_article
from travel_guide.ingest.embed import embed_all
from travel_guide.ingest.load import reload
from travel_guide.ingest.parse import parse_dump
from travel_guide.retrieve import Filters, InvalidRequest, Near, RetrievalError, build_query

pytestmark = pytest.mark.db

EDITED = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
HALIFAX = (44.65, -63.57)
PEGGYS_COVE = (44.49, -63.92)  # the listing's own point, about 30 km from Halifax's


def vec(*head: float) -> list[float]:
    return list(head) + [0.0] * (384 - len(head))


class Fixed:
    """A fake embedder that answers every question with one vector."""

    def __init__(self, *head: float) -> None:
        self.vector = np.array(vec(*head), dtype=np.float32)

    def embed(self, texts):
        return np.stack([self.vector for _ in texts])


QUERY = Fixed(1.0, 0.0)


def add_recipe(conn, model=MODEL_NAME) -> int:
    return conn.execute(
        "INSERT INTO ingest_recipes (embedding_model, chunker_version) VALUES (%s, '1')"
        " RETURNING id",
        (model,),
    ).fetchone()[0]


def add_article(conn, title, path, province, point=None, kind="city") -> int:
    lat, lon = point or (None, None)
    return conn.execute(
        "INSERT INTO articles (title, source_url, region_path, province, article_type, lat, lon,"
        " last_edited) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
        (title, f"https://en.wikivoyage.org/wiki/{title}", path, province, kind, lat, lon, EDITED),
    ).fetchone()[0]


def add_chunk(conn, recipe, article, key, embedding, listing=None, point=None):
    lat, lon = point or (None, None)
    conn.execute(
        "INSERT INTO chunks (chunk_key, article_id, recipe_id, chunk_kind, listing_type,"
        " listing_name, section, lat, lon, content, embedding)"
        " VALUES (%s, %s, %s, %s, %s, %s, 'Eat', %s, %s, %s, %s::vector)",
        (key, article, recipe, "listing" if listing else "text", listing and listing[0])
        + (listing and listing[1], lat, lon, f"content of {key}", str(embedding)),
    )


@pytest.fixture
def db(conn):
    """Six chunks, nearest to QUERY first in this order."""
    recipe = add_recipe(conn)
    path = ["Canada", "Nova Scotia", "Halifax"]
    halifax = add_article(conn, "Halifax", path, "Nova Scotia", HALIFAX)
    add_chunk(conn, recipe, halifax, "halifax", vec(1.0, 0.0))
    add_chunk(conn, recipe, halifax, "chowder", vec(0.9, 0.1), ("eat", "Chowder"), PEGGYS_COVE)
    montreal = add_article(conn, "Montréal", ["Canada", "Quebec", "Montréal"], "Quebec")
    add_chunk(conn, recipe, montreal, "montreal", vec(0.8, 0.2))
    yukon = add_article(conn, "Whitehorse", ["Canada", "Yukon", "Whitehorse"], "Yukon")
    add_chunk(conn, recipe, yukon, "whitehorse", vec(0.7, 0.3))
    national = add_article(conn, "Driving in Canada", ["Canada", "Driving"], None, kind="topic")
    add_chunk(conn, recipe, national, "driving", vec(0.6, 0.4))
    prairies = add_article(conn, "Prairies", ["Canada", "Prairies"], None, (52, -106), "region")
    add_chunk(conn, recipe, prairies, "prairies", vec(0.5, 0.5))
    return conn


def keys(conn, question="q", **kwargs):
    return [hit.chunk_key for hit in r.retrieve(conn, question, embedder=QUERY, **kwargs)]


def test_nearest_first_and_k_respected(db):
    hits = r.retrieve(db, "q", k=3, embedder=QUERY)
    assert [h.chunk_key for h in hits] == ["halifax", "chowder", "montreal"]
    assert hits[0].similarity == pytest.approx(1.0)
    assert hits[0].article_title == "Halifax" and hits[0].distance_km is None
    assert hits[1].listing_name == "Chowder" and hits[1].chunk_kind == "listing"


def test_province_keeps_pages_without_a_province(db):
    # Prairies has no province either: it spans three, and stays in (ADR 0014).
    assert keys(db, province="nova scotia") == ["halifax", "chowder", "driving", "prairies"]


def test_region_matches_any_case_and_accents_and_drops_national_pages(db):
    assert keys(db, region="MONTREAL") == ["montreal"]
    assert keys(db, region="Halifax") == ["halifax", "chowder"]


def test_list_regions_lists_every_path_name_once(db):
    regions = r.list_regions(db)
    assert regions == sorted(set(regions))
    assert {"Canada", "Nova Scotia", "Halifax", "Montréal", "Driving"} <= set(regions)


def test_unknown_region_is_refused(db):
    with pytest.raises(InvalidRequest, match="unknown region"):
        keys(db, region="Atlantis")


def test_filters_combine(db):
    assert keys(db, province="Yukon", region="Halifax") == []
    assert keys(db, province="Yukon", listing_types=["eat"]) == []


def test_listing_types_keep_listings_only(db):
    assert keys(db, listing_types=["eat", "eat", "drink"]) == ["chowder"]


def test_near_uses_a_listings_own_point_else_its_articles(db):
    assert keys(db, near=Near(*PEGGYS_COVE, 5)) == ["chowder"]
    # Halifax's text chunk has the article's point; the national page has none and drops out.
    assert keys(db, near=Near(*HALIFAX, 5)) == ["halifax"]


def test_distance_is_in_km(db):
    (hit,) = r.retrieve(db, "q", near=Near(44.59, -63.92, 20), embedder=QUERY)
    assert hit.chunk_key == "chowder"
    assert hit.distance_km == pytest.approx(11.12, abs=0.05)  # 0.1 degree of latitude


def test_empty_database_is_not_loaded(conn):
    with pytest.raises(RetrievalError, match="not loaded"):
        keys(conn)


def test_another_model_is_refused(db):
    db.execute("UPDATE ingest_recipes SET embedding_model = 'other/model'")
    with pytest.raises(RetrievalError, match="another embedding model"):
        keys(db)


def test_two_recipes_are_refused(db):
    add_recipe(db, "other/model")
    with pytest.raises(RetrievalError, match="more than one"):
        keys(db)


@pytest.fixture
def crowded(conn):
    """300 Nova Scotia decoys all nearer to QUERY than the 3 Yukon chunks, with an HNSW index:
    without iterative scan, the index returns its nearest candidates and the filter keeps none."""
    recipe = add_recipe(conn)
    decoys = add_article(conn, "Decoys", ["Canada", "Nova Scotia", "Decoys"], "Nova Scotia")
    for i in range(300):
        add_chunk(conn, recipe, decoys, f"decoy{i}", vec(1.0, i * 0.001))
    yukon = add_article(conn, "Whitehorse", ["Canada", "Yukon", "Whitehorse"], "Yukon")
    for i in range(3):
        add_chunk(conn, recipe, yukon, f"match{i}", vec(i * 0.01, 1.0))
    conn.execute("CREATE INDEX ON chunks USING hnsw (embedding vector_cosine_ops)")
    # 303 rows and no statistics: without these the planner filters first and sorts exactly.
    conn.execute("SET LOCAL enable_seqscan = off")
    conn.execute("SET LOCAL enable_sort = off")
    return conn


def index_search(conn, iterative: str):
    conn.execute(r._SETUP)
    conn.execute("SELECT set_config('hnsw.iterative_scan', %s, true)", (iterative,))
    sql, params = build_query(str(QUERY.vector.tolist()), Filters(province="Yukon"), 3)
    return conn.execute(sql, params).fetchall()


def test_iterative_scan_finds_matches_beyond_the_first_candidates(crowded):
    assert len(index_search(crowded, "off")) < 3  # the control: the test can fail
    assert len(index_search(crowded, "strict_order")) == 3


def test_short_index_result_falls_back_to_an_exact_search(crowded, monkeypatch):
    calls = []
    search = r._search

    def spy(*args, **kwargs):
        rows = search(*args, **kwargs)
        calls.append((kwargs.get("exact", False), len(rows)))
        return rows

    # A scan budget far below the 300 decoys: the iterative scan stops before the matches.
    limited = r._SETUP + ",\n    set_config('hnsw.max_scan_tuples', '50', true)"
    monkeypatch.setattr(r, "_SETUP", limited)
    monkeypatch.setattr(r, "_search", spy)
    assert sorted(keys(crowded, province="Yukon", k=3)) == ["match0", "match1", "match2"]
    assert calls[0][1] < 3 and calls[1] == (True, 3)


FIXTURE = Path(__file__).parent / "fixtures" / "parse_sample.xml"


def test_real_question_finds_the_real_listing(conn):
    """Question and chunks through the real model: the vectors agree."""
    conn.execute("SELECT 1")  # reload() then runs in a savepoint, rolled back with the test
    embedder = get_embedder()
    articles = parse_dump(FIXTURE)
    chunks = [chunk_article(a, embedder) for a in articles]
    reload(conn, articles, chunks, embed_all([c for cs in chunks for c in cs], embedder))
    (hit,) = r.retrieve(conn, "Where can I eat seafood chowder?", k=1)
    assert hit.listing_name == "Chowder House"
