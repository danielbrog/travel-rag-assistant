from datetime import UTC, datetime

import psycopg
import pytest
from psycopg import errors

pytestmark = pytest.mark.db

EDITED = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)


def vec(*head: float) -> str:
    """A 384-dim vector literal: the given leading values, then zeros."""
    values = list(head) + [0.0] * (384 - len(head))
    return "[" + ",".join(str(v) for v in values) + "]"


def add_recipe(conn: psycopg.Connection) -> int:
    return conn.execute(
        "INSERT INTO ingest_recipes (embedding_model, chunker_version) VALUES (%s, %s) "
        "RETURNING id",
        ("sentence-transformers/all-MiniLM-L6-v2", "1"),
    ).fetchone()[0]


def add_article(conn: psycopg.Connection, title: str = "Halifax") -> int:
    return conn.execute(
        "INSERT INTO articles (title, source_url, region_path, province, article_type,"
        " article_quality, lat, lon, last_edited) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
        " RETURNING id",
        (
            title,
            f"https://en.wikivoyage.org/wiki/{title}",
            ["Canada", "Nova Scotia", "Halifax"],
            "Nova Scotia",
            "city",
            "guide",
            44.65,
            -63.57,
            EDITED,
        ),
    ).fetchone()[0]


def add_chunk(conn, article_id, recipe_id, key, /, embedding=None, **overrides) -> int:
    row = {
        "chunk_key": key,
        "article_id": article_id,
        "recipe_id": recipe_id,
        "chunk_kind": "text",
        "listing_type": None,
        "listing_name": None,
        "section": "Understand",
        "lat": None,
        "lon": None,
        "activities": [],
        "seasons": [],
        "content": "Halifax is the capital of Nova Scotia.",
        "embedding": embedding or vec(1.0),
    } | overrides
    cols = ", ".join(row)
    marks = ", ".join("%s::vector" if c == "embedding" else "%s" for c in row)
    return conn.execute(
        f"INSERT INTO chunks ({cols}) VALUES ({marks}) RETURNING id", list(row.values())
    ).fetchone()[0]


@pytest.fixture
def ids(conn):
    return add_article(conn), add_recipe(conn)


def test_text_and_listing_chunks_round_trip(conn, ids):
    article_id, recipe_id = ids
    add_chunk(conn, article_id, recipe_id, "halifax#understand#0", activities=["city life"])
    add_chunk(
        conn,
        article_id,
        recipe_id,
        "halifax#eat#bluenose",
        embedding=vec(0.5, 0.25),
        chunk_kind="listing",
        listing_type="eat",
        listing_name="Bluenose II Restaurant",
        section="Eat",
        lat=44.6476,
        lon=-63.5728,
        seasons=["summer", "fall"],
        content="Bluenose II Restaurant (Eat, Halifax, Nova Scotia). 1824 Hollis St.",
    )
    rows = conn.execute(
        "SELECT c.chunk_key, c.chunk_kind, c.listing_name, c.activities, c.seasons, c.lat,"
        " c.embedding::text, a.title, a.region_path, a.last_edited, r.embedding_model"
        " FROM chunks c JOIN articles a ON a.id = c.article_id"
        " JOIN ingest_recipes r ON r.id = c.recipe_id ORDER BY c.chunk_key"
    ).fetchall()
    eat, understand = rows
    assert eat[:6] == (
        "halifax#eat#bluenose",
        "listing",
        "Bluenose II Restaurant",
        [],
        ["summer", "fall"],
        44.6476,
    )
    assert [float(v) for v in eat[6].strip("[]").split(",")][:3] == [0.5, 0.25, 0.0]
    assert eat[7:] == (
        "Halifax",
        ["Canada", "Nova Scotia", "Halifax"],
        EDITED,
        "sentence-transformers/all-MiniLM-L6-v2",
    )
    assert understand[:5] == ("halifax#understand#0", "text", None, ["city life"], [])


@pytest.mark.parametrize(
    ("overrides", "error"),
    [
        ({"chunk_kind": "image"}, errors.CheckViolation),
        ({"chunk_kind": "listing"}, errors.CheckViolation),  # listing without listing_type
        ({"listing_type": "eat"}, errors.CheckViolation),  # text chunk with listing_type
        ({"listing_name": "Somewhere"}, errors.CheckViolation),  # text chunk with a name
        ({"lat": 44.6}, errors.CheckViolation),  # lat without lon
        ({"content": None}, errors.NotNullViolation),
        ({"article_id": 999_999}, errors.ForeignKeyViolation),
        ({"recipe_id": 32_000}, errors.ForeignKeyViolation),
        ({"embedding": "[1,2,3]"}, errors.DataException),  # wrong dimension
    ],
)
def test_structure_is_enforced(conn, ids, overrides, error):
    article_id, recipe_id = ids
    with pytest.raises(error), conn.transaction():
        add_chunk(conn, article_id, recipe_id, "bad", **overrides)


def test_listing_name_may_be_empty(conn, ids):
    article_id, recipe_id = ids
    add_chunk(conn, article_id, recipe_id, "k", chunk_kind="listing", listing_type="see")


def test_chunk_key_and_article_title_are_unique(conn, ids):
    article_id, recipe_id = ids
    add_chunk(conn, article_id, recipe_id, "same")
    with pytest.raises(errors.UniqueViolation), conn.transaction():
        add_chunk(conn, article_id, recipe_id, "same")
    with pytest.raises(errors.UniqueViolation), conn.transaction():
        add_article(conn)


def test_deleting_an_article_deletes_its_chunks_but_recipes_are_protected(conn, ids):
    article_id, recipe_id = ids
    add_chunk(conn, article_id, recipe_id, "a")
    with pytest.raises(errors.ForeignKeyViolation), conn.transaction():
        conn.execute("DELETE FROM ingest_recipes WHERE id = %s", (recipe_id,))
    conn.execute("DELETE FROM articles WHERE id = %s", (article_id,))
    assert conn.execute("SELECT count(*) FROM chunks").fetchone()[0] == 0


def test_cosine_distance_orders_nearest_first(conn, ids):
    article_id, recipe_id = ids
    add_chunk(conn, article_id, recipe_id, "far", embedding=vec(0.0, 1.0))
    add_chunk(conn, article_id, recipe_id, "near", embedding=vec(1.0, 0.1))
    add_chunk(conn, article_id, recipe_id, "middle", embedding=vec(1.0, 1.0))
    keys = [
        r[0]
        for r in conn.execute(
            "SELECT chunk_key FROM chunks ORDER BY embedding <=> %s::vector", (vec(1.0),)
        )
    ]
    assert keys == ["near", "middle", "far"]
