from pathlib import Path

import numpy as np
import pytest
from test_ingest_chunk import Words

from travel_guide.ingest.chunk import CHUNKER_VERSION, chunk_article
from travel_guide.ingest.load import INDEX, reload
from travel_guide.ingest.parse import parse_dump

pytestmark = pytest.mark.db

FIXTURE = Path(__file__).parent / "fixtures" / "parse_sample.xml"


@pytest.fixture
def tx(conn):
    """reload() commits its own transaction; an open outer one turns it into a savepoint, so the
    conn fixture's rollback still undoes everything."""
    conn.execute("SELECT 1")
    return conn


@pytest.fixture(scope="module")
def sample():
    articles = parse_dump(FIXTURE)
    chunks = [chunk_article(a, Words()) for a in articles]
    n = sum(map(len, chunks))
    vectors = np.zeros((n, 384), dtype=np.float32)
    vectors[np.arange(n), np.arange(n) % 384] = 1.0  # distinct unit vectors
    return articles, chunks, vectors


def counts(conn):
    return conn.execute(
        "SELECT (SELECT count(*) FROM articles), (SELECT count(*) FROM chunks),"
        " (SELECT count(*) FROM ingest_recipes)"
    ).fetchone()


def test_fresh_load(tx, sample):
    articles, chunks, vectors = sample
    reload(tx, articles, chunks, vectors)
    assert counts(tx) == (len(articles), len(vectors), 1)
    lead, tags = tx.execute(
        "SELECT section, activities FROM chunks WHERE chunk_key = 'Marlowe Harbour#s0#t0'"
    ).fetchone()
    assert (lead, tags) == (None, [])
    listing = tx.execute(
        "SELECT listing_type, listing_name FROM chunks WHERE chunk_kind = 'listing'"
        " AND listing_name = 'Chowder House'"
    ).fetchone()
    assert listing == ("eat", "Chowder House")


def test_reload_replaces_everything_and_keeps_one_recipe(tx, sample):
    articles, chunks, vectors = sample
    tx.execute("INSERT INTO ingest_recipes (embedding_model, chunker_version) VALUES ('old', '0')")
    reload(tx, articles, chunks, vectors)
    reload(tx, articles, chunks, vectors)
    assert counts(tx) == (len(articles), len(vectors), 1)
    assert tx.execute("SELECT chunker_version FROM ingest_recipes").fetchone() == (CHUNKER_VERSION,)


def index_definition(conn):
    row = conn.execute("SELECT indexdef FROM pg_indexes WHERE indexname = %s", (INDEX,))
    return row.fetchone()


def test_a_failed_load_keeps_the_old_data(tx, sample):
    articles, chunks, vectors = sample
    reload(tx, articles, chunks, vectors)
    bad = vectors[:, :10]  # wrong width: the insert fails after the tables were emptied
    with pytest.raises(Exception, match="dimensions"):
        reload(tx, articles, chunks, bad)
    assert counts(tx) == (len(articles), len(vectors), 1)
    assert index_definition(tx) is not None  # the dropped index came back with the rollback


def test_vector_index_is_built(tx, sample):
    articles, chunks, vectors = sample
    reload(tx, articles, chunks, vectors)
    assert "hnsw (embedding vector_cosine_ops)" in index_definition(tx)[0]
    # The table is too small for the planner to use the index; this checks the vectors.
    query = "[" + ",".join("1" if k == 3 else "0" for k in range(384)) + "]"
    nearest = tx.execute(
        "SELECT chunk_key FROM chunks ORDER BY embedding <=> %s::vector LIMIT 1", (query,)
    ).fetchone()[0]
    keys = [c.key for article_chunks in chunks for c in article_chunks]
    assert nearest == keys[3]
