"""Chunk and embed the parsed articles and load them into Postgres, replacing what is there.

python -m travel_guide.ingest.embed [--dry-run] [--limit N]

Reads DATA_DIR/processed/articles.jsonl and loads into DATABASE_URL (for Neon, its direct URL).
Everything is embedded before the database is touched, then one transaction swaps the data
(ADR 0013). --dry-run only chunks and prints the measurements; --limit N loads the first N
articles, for a quick local try (it still replaces everything).
"""

import argparse
import io
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np
import psycopg
from psycopg.conninfo import conninfo_to_dict

from travel_guide.config import get_settings
from travel_guide.db.connection import connect
from travel_guide.embeddings import DIMENSIONS, MAX_TOKENS, Embedder
from travel_guide.ingest.chunk import (
    MIN_TEXT_TOKENS,
    Chunk,
    TokenCounter,
    chunk_article,
    listing_core,
)
from travel_guide.ingest.load import INDEX, reload
from travel_guide.ingest.models import Article

PROGRESS_EVERY = 2000


def read_articles(path: Path) -> list[Article]:
    with path.open(encoding="utf-8") as f:
        articles = [Article.model_validate_json(line) for line in f if line.strip()]
    if not articles:
        raise ValueError(f"no articles in {path}")
    return articles


def embed_all(chunks: list[Chunk], embedder: Embedder) -> np.ndarray:
    """Vectors in the chunks' order. Embedded shortest first, so a batch pads little: mixing
    200-token text with short listings made the full load about 40% slower."""
    order = np.argsort([len(c.embed_text) for c in chunks], kind="stable")
    vectors = np.empty((len(chunks), DIMENSIONS), dtype=np.float32)
    for start in range(0, len(chunks), PROGRESS_EVERY):
        part = order[start : start + PROGRESS_EVERY]
        vectors[part] = embedder.embed([chunks[i].embed_text for i in part])
        print(f"  embedded {start + len(part)} of {len(chunks)}", file=sys.stderr)
    return vectors


def format_dry_run(articles: list[Article], counter: TokenCounter) -> str:
    chunks = [c for a in articles for c in chunk_article(a, counter)]
    kept = [c for c in chunks if c.kind == "text"]
    unfloored = sum(
        c.kind == "text" for a in articles for c in chunk_article(a, counter, min_tokens=0)
    )
    listings = [c for c in chunks if c.kind == "listing"]
    items = [item for a in articles for s in a.sections for item in s.listings]
    name_only = sum(1 for item in items if item.name and not listing_core(item))
    lines = [
        f"articles:        {len(articles)}",
        f"text chunks:     {len(kept)}  (dropped under {MIN_TEXT_TOKENS} tokens: "
        f"{unfloored - len(kept)})",
        f"listing chunks:  {len(listings)}  (skipped empty: {len(items) - len(listings)}, "
        f"name only: {name_only})",
        "  " + ", ".join(f"{t} {n}" for t, n in Counter(c.listing_type for c in listings).items()),
    ]
    for label, group in (("text", kept), ("listing", listings)):
        sizes = np.array([len(counter.token_spans(c.embed_text)) for c in group] or [0])
        p50, p90, p99 = np.percentile(sizes, [50, 90, 99]).astype(int)
        lines.append(
            f"{label} tokens embedded: p50 {p50}, p90 {p90}, p99 {p99}, max {sizes.max()}, "
            f"over {MAX_TOKENS}: {int((sizes > MAX_TOKENS).sum())}, total {sizes.sum()}"
        )
    return "\n".join(lines)


def _is_local(url: str) -> bool:
    return conninfo_to_dict(url).get("host") in (None, "", "localhost", "127.0.0.1", "::1")


def _positive(value: str) -> int:
    if (number := int(value)) < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return number


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="chunk and measure only")
    parser.add_argument("--limit", type=_positive, help="load only the first N articles")
    args = parser.parse_args(argv)
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="replace")
    settings = get_settings()
    started = time.monotonic()
    try:
        articles = read_articles(settings.data_dir / "processed" / "articles.jsonl")
        articles = articles[: args.limit]
        embedder = Embedder()
        if args.dry_run:
            print(format_dry_run(articles, embedder))
            return 0
        print(f"database: {'local' if _is_local(settings.database_url) else 'remote'}")
        with connect() as probe:  # fail now, not after embedding: reachable and migrated
            probe.execute("SELECT 1 FROM chunks LIMIT 0")
        chunks = [chunk_article(a, embedder) for a in articles]
        flat = [c for article_chunks in chunks for c in article_chunks]
        if not flat:
            raise ValueError("no chunks to load")  # never empty the tables for nothing
        print(f"embedding {len(flat)} chunks from {len(articles)} articles...", file=sys.stderr)
        vectors = embed_all(flat, embedder)
        print("loading...", file=sys.stderr)
        with connect() as conn:
            reload(conn, articles, chunks, vectors)
            table, index = conn.execute(
                "SELECT pg_total_relation_size('chunks'), pg_relation_size(%s::regclass)", (INDEX,)
            ).fetchone()
    except (OSError, ValueError, psycopg.Error) as exc:
        print(f"embed failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    text = sum(c.kind == "text" for c in flat)
    print(f"loaded {len(articles)} articles, {text} text chunks, {len(flat) - text} listing chunks")
    print(f"chunks table {table / 2**20:.0f} MB, of which vector index {index / 2**20:.0f} MB")
    print(f"took {time.monotonic() - started:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
