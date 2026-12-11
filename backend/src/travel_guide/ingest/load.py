"""Replace everything in the database with a fresh load of articles and chunks (ADR 0013).

One transaction: drop the vector index, empty both tables, insert, rebuild the index. A failure
anywhere rolls back to the old data and index. Tags (slice 5) start empty and are rebuilt after
every load.
"""

from collections.abc import Sequence

import numpy as np
import psycopg

from travel_guide.embeddings import MODEL_NAME
from travel_guide.ingest.chunk import CHUNKER_VERSION, Chunk
from travel_guide.ingest.models import Article

INDEX = "chunks_embedding_hnsw_idx"
BATCH = 500

_INSERT_ARTICLE = """
    INSERT INTO articles (title, source_url, region_path, province, article_type,
                          article_quality, lat, lon, last_edited)
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id
"""
_INSERT_CHUNK = """
    INSERT INTO chunks (chunk_key, article_id, recipe_id, chunk_kind, listing_type,
                        listing_name, section, lat, lon, content, embedding)
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector)
"""


def reload(
    conn: psycopg.Connection,
    articles: Sequence[Article],
    chunks: Sequence[Sequence[Chunk]],
    vectors: np.ndarray,
) -> None:
    """chunks[i] belongs to articles[i]; row k of vectors to the k-th chunk in that order."""
    if sum(map(len, chunks)) != len(vectors):
        raise ValueError(f"{sum(map(len, chunks))} chunks but {len(vectors)} vectors")
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(f"DROP INDEX IF EXISTS {INDEX}")
        # The recipe table is emptied too: after a full load exactly one recipe is in use.
        cur.execute("TRUNCATE chunks, articles, ingest_recipes")
        cur.execute(
            "INSERT INTO ingest_recipes (embedding_model, chunker_version) VALUES (%s, %s)"
            " RETURNING id",
            (MODEL_NAME, CHUNKER_VERSION),
        )
        recipe = cur.fetchone()[0]
        cur.executemany(
            _INSERT_ARTICLE,
            [
                (a.title, a.source_url, a.region_path, a.province, a.article_type)
                + (a.article_quality, a.lat, a.lon, a.last_edited)
                for a in articles
            ],
            returning=True,
        )
        # returning=True leaves one result per article; results() steps through them.
        article_ids = [cur.fetchone()[0] for _ in cur.results()]
        rows = (
            (c.key, article_id, recipe, c.kind, c.listing_type, c.listing_name, c.section)
            + (c.lat, c.lon, c.content)
            for article_id, article_chunks in zip(article_ids, chunks, strict=True)
            for c in article_chunks
        )
        batch = []
        for row, vector in zip(rows, vectors, strict=True):
            batch.append((*row, _vector_literal(vector)))
            if len(batch) == BATCH:
                cur.executemany(_INSERT_CHUNK, batch)
                batch = []
        if batch:
            cur.executemany(_INSERT_CHUNK, batch)
        # A single-process build: Docker's small /dev/shm can break a parallel one.
        cur.execute("SET LOCAL maintenance_work_mem = '256MB'")
        cur.execute("SET LOCAL max_parallel_maintenance_workers = 0")
        cur.execute(f"CREATE INDEX {INDEX} ON chunks USING hnsw (embedding vector_cosine_ops)")
        cur.execute("ANALYZE articles, chunks")


def _vector_literal(vector: np.ndarray) -> str:
    return "[" + ",".join(f"{x:.7g}" for x in vector) + "]"
