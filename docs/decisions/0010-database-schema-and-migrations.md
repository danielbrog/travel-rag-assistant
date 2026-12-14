# 0010. Database schema, migrations and driver

- Status: Accepted
- Date: 2026-12-10

## Context

[0004](0004-postgres-pgvector-on-neon.md) chose Postgres + pgvector, on Neon in production and in Docker locally. This slice sets up the first schema and how it changes over time. Constraints:

- Neon's free plan: 1 GB of storage, 100 compute hours a month, and two connection URLs: a **direct** one and a **pooled** one through PgBouncer in transaction mode. Neon recommends the direct URL for migrations and bulk loads.
- Neon runs Postgres 18 with pgvector 0.8.7 (checked in the project on 2026-12-10). The moving `pgvector/pgvector:pg18` Docker tag already ships pgvector 1.0.0, which changes some index search defaults.
- The secret scan (`scripts/scan_secrets.py`) blocks any committed database URL with a password.
- Size, measured from the 2026-12-01 dump: 1,246 Canadian articles, about 24,700 listings and about 22,100 text chunks, so about 47,000 chunks.

## Decision

- **Migrations:** numbered plain `.sql` files in `backend/src/travel_guide/db/migrations/` and a small runner (`python -m travel_guide.db.migrate`). It applies files not yet recorded in `schema_migrations`, each in its own transaction under a transaction-scoped advisory lock (which works through Neon's pooler). Forward only: a change is a new file, never an edit to an applied one. Because each file runs in a transaction, a file can't contain `BEGIN`/`COMMIT` or statements that refuse to run in a transaction, such as `CREATE INDEX CONCURRENTLY`; the runner needs an autocommit connection to manage those transactions itself. Migrations run by hand from a developer machine, against Neon's direct URL; never from Lambda or Terraform.
- **Driver:** psycopg 3, synchronous, with the `binary` extra (bundled libpq, so the Lambda image needs no system packages). Prepared statements are turned off (`prepare_threshold=None`) so the same code works through Neon's pooler. Vectors are sent as text literals cast to `vector`, so `pgvector-python` isn't needed.
- **Local and CI database:** `backend/docker-compose.yml`, image pinned to `pgvector/pgvector:0.8.7-pg18` to match Neon, bumped by hand when Neon upgrades (no Dependabot entry, which would propose versions Neon doesn't run). No password (trust auth), listening on 127.0.0.1 only; it holds only public Wikivoyage text. CI runs the same compose file.
- **Schema:**
  - `articles`: one row per Wikivoyage article, with the facts all its chunks share (title, URL, region path, province, type, quality, coordinates, last edited).
  - `ingest_recipes`: one row per combination of embedding model and chunker version. Each chunk points at the recipe that built it, so vectors from different models or chunking rules can't be mixed without it showing.
  - `chunks`: one row per text chunk or listing, with `article_id` (deleted with its article), `recipe_id` (a recipe in use can't be deleted), the listing's own type, name and coordinates, activity and season tags, the text, and `embedding vector(384)`.
  - SQL enforces structure only: required columns, `chunk_kind`, listing fields only on listings, latitude and longitude together. Vocabularies (listing types, article quality, activities, seasons) are validated in Python at ingest, so one unexpected Wikivoyage value can't fail a whole batch.
- **Indexes:** only `chunks.article_id` for now. The HNSW index (cosine) is built by ingest after the bulk load (slice 4), because building it on a loaded table is much faster than maintaining it during inserts. Filter indexes wait for retrieval queries that show they're needed (slice 6: none needed, see [0014](0014-retrieval-query-and-filters.md)).
- **Full precision `vector(384)`, not `halfvec`:** about 4-5 KB per chunk with its HNSW entry, so roughly 200-250 MB for 47,000 chunks. Even a refresh that loads a second copy before swapping (about 400-500 MB) fits in 1 GB.

## Alternatives considered

- **Alembic:** built around SQLAlchemy models, which this project doesn't have; the vector column and index would be raw SQL anyway. It would add three libraries for no gain.
- **dbmate, golang-migrate or sqitch:** another binary to install on Windows, in CI and in the image.
- **asyncpg:** async only. Lambda serves one request per container and ingest is a sync script, so async adds a second code path and no benefit.
- **`halfvec(384)`:** half the vector storage, but the measured size fits without it. Switching later means a table rewrite and an index rebuild, cheap at this size.
- **Neon dev branch for local work and tests:** needs a password in `.env`, uses compute hours and the network.
- **All metadata on `chunks`:** simpler queries but repeats the article's facts on every chunk.

## Consequences

- Local, CI and production run the same Postgres major version and pgvector version; the image tag must be checked against Neon before launch and whenever Neon upgrades.
- The local URL is `postgresql://travel@127.0.0.1:5432/travel` (not `localhost`, which on Windows waits about 2 seconds per connection trying IPv6 first). Neon's URLs live only in `backend/.env` (direct) and SSM (pooled, for Lambda).
- The database tests never read `.env`: they use `TEST_DATABASE_URL`, refuse any non-local server and work in a throwaway `travel_test` database.
- Slice 4 owns: the chunk key format, filling `ingest_recipes`, building the HNSW index after the load, and checking the size before loading into Neon. The query side must check that its embedding model matches the stored recipe.
- The daily question counter table ([0008](0008-cost-and-abuse-guards.md)) arrives with its code in slice 7.
