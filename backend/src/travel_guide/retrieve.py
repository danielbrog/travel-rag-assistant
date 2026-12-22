"""Find the guide chunks that best match a question, with optional filters (ADR 0014).

python -m travel_guide.retrieve "question" [--province P] [--region R] [--type T]...
    [--near LAT LON [--radius-km N]] [-k N]

retrieve() embeds the question with the same model as the chunks, checks that the database was
built with that model, and returns the k nearest chunks by cosine distance, best first. It is
what slice 6b's eval and slice 7's answer endpoint call. It logs only timings, never the
question (INFO, so the CLI and the eval stay quiet), and every error message is fixed text that
never repeats the question, so errors are safe to log (ADR 0009).
The CLI takes the question as an argument, which lands in shell history: a local tool only.
"""

import argparse
import io
import logging
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

import psycopg
from psycopg.rows import dict_row
from pydantic import BaseModel, ConfigDict

from travel_guide.db.connection import connect
from travel_guide.embeddings import MODEL_NAME, Embedder, get_embedder, vector_literal
from travel_guide.vocabulary import LISTING_TYPES, ListingType, fold, province_named

DEFAULT_K = 8
MAX_K = 20
MAX_QUESTION_CHARS = 1000  # slice 7's input limit imports this; MiniLM reads ~254 tokens anyway
MAX_REGION_CHARS = 100
DEFAULT_RADIUS_KM = 50.0
MAX_RADIUS_KM = 200.0  # about Toronto to London, Ontario
EARTH_RADIUS_KM = 6371.0

logger = logging.getLogger(__name__)


class InvalidRequest(ValueError):
    """Bad input. The message is fixed text and never repeats what was sent."""


class RetrievalError(RuntimeError):
    """The database can't answer: not loaded, or built with another embedding model."""


@dataclass(frozen=True)
class Near:
    """Only chunks within radius_km of this point: a listing's own location, else its article's."""

    lat: float
    lon: float
    radius_km: float = DEFAULT_RADIUS_KM

    def __post_init__(self) -> None:
        # Written so that NaN fails too.
        if not (-90 <= self.lat <= 90 and -180 <= self.lon <= 180):
            raise InvalidRequest("near: latitude must be -90 to 90, longitude -180 to 180")
        if not 0 < self.radius_km <= MAX_RADIUS_KM:
            raise InvalidRequest(f"near: radius must be over 0 and at most {MAX_RADIUS_KM:g} km")


@dataclass(frozen=True)
class Filters:
    """Checked filters. regions holds stored spellings, already matched (see _region_names)."""

    province: str | None = None
    regions: tuple[str, ...] = ()
    listing_types: tuple[str, ...] = ()
    near: Near | None = None

    def __bool__(self) -> bool:
        return bool(self.province or self.regions or self.listing_types or self.near)


class Hit(BaseModel):
    """One retrieved chunk with what an answer needs to cite it."""

    model_config = ConfigDict(frozen=True)

    chunk_key: str
    article_title: str
    source_url: str
    section: str | None
    chunk_kind: Literal["text", "listing"]
    listing_type: ListingType | None
    listing_name: str | None
    content: str
    similarity: float  # 1 - cosine distance: 1 is the same direction as the question
    last_edited: datetime
    province: str | None
    region_path: list[str]
    article_type: str | None
    article_quality: str | None
    lat: float | None  # the listing's own location, else its article's
    lon: float | None
    distance_km: float | None = None  # only with a near filter


_COLUMNS = """
    c.chunk_key, a.title AS article_title, a.source_url, c.section, c.chunk_kind,
    c.listing_type, c.listing_name, c.content, a.last_edited, a.province, a.region_path,
    a.article_type, a.article_quality, coalesce(c.lat, a.lat) AS lat,
    coalesce(c.lon, a.lon) AS lon, 1 - (c.embedding <=> %(q)s::vector) AS similarity"""
# Haversine distance in km from the point to the chunk's location (NULL when it has none).
# least(1, ...) keeps rounding from pushing asin's argument above 1.
_DISTANCE = f"""2 * {EARTH_RADIUS_KM} * asin(sqrt(least(1,
    sin(radians(coalesce(c.lat, a.lat) - %(lat)s) / 2) ^ 2
    + cos(radians(%(lat)s)) * cos(radians(coalesce(c.lat, a.lat)))
    * sin(radians(coalesce(c.lon, a.lon) - %(lon)s) / 2) ^ 2)))"""
_FROM = "FROM chunks c JOIN articles a ON a.id = c.article_id"
# One statement: the recipe check, then iterative scan for this transaction only (ADR 0014).
# pgvector applies filters after the index scan; iterative scan keeps scanning until k rows pass
# them or the scan reaches its limits (hnsw.max_scan_tuples, memory). ef_search stays at 40.
_SETUP = """SELECT array(SELECT embedding_model FROM ingest_recipes),
    set_config('hnsw.iterative_scan', 'strict_order', true)"""


def build_query(vector: str, filters: Filters, k: int, *, exact: bool = False) -> tuple[str, dict]:
    """The search SQL and its parameters. Every value is a parameter, never part of the SQL.

    The default form orders by the bare <=> operator so Postgres can use the HNSW index. The
    exact form sorts only the rows that pass the filters (a materialized CTE never uses it).
    """
    params: dict[str, Any] = {"q": vector, "k": k}
    where = []
    columns = _COLUMNS
    if filters.province:
        # National pages (Canada, Driving in Canada...) have no province and stay in.
        where.append("(a.province = %(province)s OR a.province IS NULL)")
        params["province"] = filters.province
    if filters.regions:
        where.append("a.region_path && %(regions)s::text[]")
        params["regions"] = list(filters.regions)
    if filters.listing_types:
        where.append("c.listing_type = ANY(%(listing_types)s::text[])")
        params["listing_types"] = list(filters.listing_types)
    if filters.near:
        columns += f",\n    {_DISTANCE} AS distance_km"
        where.append(f"{_DISTANCE} <= %(radius_km)s")
        params |= {"lat": filters.near.lat, "lon": filters.near.lon}
        params["radius_km"] = filters.near.radius_km
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    if exact:
        sql = (
            f"WITH f AS MATERIALIZED (SELECT {columns}\n{_FROM}\n{where_sql})\n"
            "SELECT * FROM f ORDER BY similarity DESC LIMIT %(k)s"
        )
    else:
        sql = (
            f"SELECT {columns}\n{_FROM}\n{where_sql}\n"
            "ORDER BY c.embedding <=> %(q)s::vector LIMIT %(k)s"
        )
    return sql, params


def list_regions(conn: psycopg.Connection) -> list[str]:
    """Every name that appears in an article's region path, sorted: provinces, regions, cities."""
    rows = conn.execute(
        "SELECT DISTINCT r FROM articles, unnest(region_path) AS r ORDER BY r"
    ).fetchall()
    return [r for (r,) in rows]


def retrieve(
    conn: psycopg.Connection,
    question: str,
    *,
    k: int = DEFAULT_K,
    province: str | None = None,
    region: str | None = None,
    listing_types: Sequence[str] | None = None,
    near: Near | None = None,
    embedder: Embedder | None = None,
) -> list[Hit]:
    """The k chunks nearest to the question that pass the filters, best first ([] if none).

    Raises InvalidRequest for bad input and RetrievalError when the database isn't loaded or was
    built with another model. Runs in its own transaction; inside one already open it runs in a
    savepoint, and the iterative-scan setting then stays on until that transaction ends.
    """
    question = question.strip()
    if not question:
        raise InvalidRequest("question is empty")
    if len(question) > MAX_QUESTION_CHARS:
        raise InvalidRequest(f"question is longer than {MAX_QUESTION_CHARS} characters")
    if isinstance(k, bool) or not isinstance(k, int) or not 1 <= k <= MAX_K:
        raise InvalidRequest(f"k must be 1 to {MAX_K}")
    if province is not None and (province := province_named(province)) is None:
        raise InvalidRequest("unknown province")
    if region is not None and not 1 <= len(region := region.strip()) <= MAX_REGION_CHARS:
        raise InvalidRequest(f"region must be 1 to {MAX_REGION_CHARS} characters")
    types = tuple(dict.fromkeys(listing_types or ()))
    if not LISTING_TYPES.issuperset(types):
        raise InvalidRequest("unknown listing type")

    # Embed before opening the transaction, so none is held open while the model runs. Each
    # step logs as it finishes, so a search killed at the timeout still shows where it stopped.
    # load: building the model, on this copy's first search (0 after; the library import is
    # before the app starts); embed: includes the first inference's warm-up; query: the whole
    # transaction.
    started = time.perf_counter()
    model = embedder or get_embedder()
    loaded = time.perf_counter()
    logger.info("search: load_ms=%d", (loaded - started) * 1000)
    vector = vector_literal(model.embed([question])[0])
    embedded = time.perf_counter()
    logger.info("search: embed_ms=%d", (embedded - loaded) * 1000)
    with conn.transaction():
        models = conn.execute(_SETUP).fetchone()[0]
        _check_recipe(models)
        regions = _region_names(conn, region) if region is not None else ()
        filters = Filters(province, regions, types, near)
        rows = _search(conn, vector, filters, k)
        if filters and len(rows) < k:
            # The scan may have stopped at its limits before k rows passed the filters.
            rows = _search(conn, vector, filters, k, exact=True)
    logger.info("search: query_ms=%d", (time.perf_counter() - embedded) * 1000)
    return [Hit(**row) for row in rows]


def _check_recipe(models: list[str]) -> None:
    """Questions and chunks must come from the same model, or distances mean nothing."""
    if not models:
        raise RetrievalError("database not loaded: run ingest.embed")
    if len(models) > 1:
        raise RetrievalError("database holds more than one embedding recipe: re-run ingest.embed")
    if models[0] != MODEL_NAME:
        raise RetrievalError("database built with another embedding model: re-run ingest.embed")


def _region_names(conn: psycopg.Connection, region: str) -> tuple[str, ...]:
    """The stored spellings that match region in any case or accents: "montreal" -> Montréal."""
    key = fold(region)
    names = tuple(name for name in list_regions(conn) if fold(name) == key)
    if not names:
        raise InvalidRequest("unknown region")
    return names


def _search(
    conn: psycopg.Connection, vector: str, filters: Filters, k: int, *, exact: bool = False
) -> list[dict]:
    sql, params = build_query(vector, filters, k, exact=exact)
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(sql, params).fetchall()


def format_hit(rank: int, hit: Hit) -> str:
    where = " › ".join(filter(None, [hit.article_title, hit.section]))
    parts = [f"{rank:>2}. {hit.similarity:.3f}  {where}"]
    if hit.listing_type:
        parts.append(f"[{hit.listing_type}: {hit.listing_name or '?'}]")
    parts.append(hit.province or "(national)")
    if hit.distance_km is not None:
        parts.append(f"{hit.distance_km:.1f} km")
    snippet = " ".join(hit.content.split())
    snippet = snippet if len(snippet) <= 150 else snippet[:149] + "…"
    return "  ".join(parts) + f"\n    {snippet}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("question")
    parser.add_argument("--province", help="a province or territory, any case or accents")
    parser.add_argument("--region", help="a region, city or park name from the region paths")
    parser.add_argument("--type", dest="types", action="append", choices=sorted(LISTING_TYPES))
    parser.add_argument("--near", nargs=2, type=float, metavar=("LAT", "LON"))
    parser.add_argument("--radius-km", type=float, help=f"default {DEFAULT_RADIUS_KM:g}")
    parser.add_argument("-k", type=int, default=DEFAULT_K, help=f"1 to {MAX_K}")
    args = parser.parse_args(argv)
    if args.radius_km is not None and args.near is None:
        parser.error("--radius-km needs --near")
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="replace")
    try:
        radius = DEFAULT_RADIUS_KM if args.radius_km is None else args.radius_km
        near = Near(*args.near, radius) if args.near else None
        with connect() as conn:
            hits = retrieve(
                conn,
                args.question,
                k=args.k,
                province=args.province,
                region=args.region,
                listing_types=args.types,
                near=near,
            )
    except (InvalidRequest, RetrievalError, psycopg.Error, OSError) as exc:
        print(f"retrieve failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print("\n".join(format_hit(i, hit) for i, hit in enumerate(hits, 1)) or "no matching chunks")
    return 0


if __name__ == "__main__":
    sys.exit(main())
