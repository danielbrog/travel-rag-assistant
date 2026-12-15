# 0014. Retrieval query and filters

- Status: Accepted
- Date: 2026-12-14

## Context

[0013](0013-chunking-embedding-and-loading.md) loads 42,387 chunks (16,223 text, 26,164 listings) with all-MiniLM-L6-v2 vectors and an HNSW cosine index. Retrieval turns a question into the chunks most likely to answer it, optionally narrowed by province, region, listing type or distance from a point ([0003](0003-chunks-and-metadata.md)). Slice 6b's eval and slice 7's answer endpoint both call it. pgvector 0.8 applies filters after the index scan, so without help a selective filter can return fewer rows than exist. The deployed app reaches Neon through its pooled URL (PgBouncer in transaction mode), where a plain `SET` would leak to other clients.

## Decision

1. **A function and a CLI, no HTTP route yet.** `travel_guide.retrieve.retrieve(conn, question, *, k, province, region, listing_types, near, embedder) -> list[Hit]`, plus `python -m travel_guide.retrieve`. A public route would reach the embedder and Neon before slice 7 adds the access code and daily cap ([0008](0008-cost-and-abuse-guards.md)). 6b relies on `Hit.article_title` and `k`; slice 7 cites from `article_title`, `section`, `source_url` and `last_edited`.
2. **Same model on both sides.** The question is embedded by the shared `Embedder`, built once per process (`get_embedder()`). Before every search, one statement checks that `ingest_recipes` holds exactly one row and that it names `MODEL_NAME`; otherwise `RetrievalError`. Every query, not once at startup: a warm Lambda can outlive a reload. The chunker version isn't compared, because it doesn't change whether question and chunk vectors are comparable.
3. **Search:** `ORDER BY embedding <=> question LIMIT k` (bare operator, so the HNSW index can serve it), with `similarity = 1 − cosine distance` selected beside it. The same statement as the recipe check runs `set_config('hnsw.iterative_scan', 'strict_order', true)`, which is `SET LOCAL`: it lasts until the transaction ends, so it is safe with PgBouncer. `retrieve()` opens its own transaction; called inside one that is already open, it runs in a savepoint and the setting stays on until that outer transaction ends, so slice 7 should call it outside any transaction of its own. `ef_search` (40) and `max_scan_tuples` (20,000) stay at pgvector's defaults; the measurements below showed no gain from raising them.
4. **Exact fallback.** If a filtered search returns fewer than k rows, it runs again as an exact search: a `MATERIALIZED` CTE of the filtered rows, sorted by similarity. An iterative scan can stop at its limits (`max_scan_tuples`, or `work_mem` × `hnsw.scan_mem_multiplier`) before k rows pass the filter. Without the fallback, a short result could mean "the scan gave up" rather than "nothing else matches", and the answer would wrongly say the guide doesn't cover it.
5. **Filters** (AND-ed; every value a query parameter):
   - **Province:** `province = X OR province IS NULL`, so national pages stay in. The name is matched in any case or accents (`vocabulary.province_named`). On the 2026-12-01 dump 26 articles have no province: Canada, 13 Canada-wide topics, 4 itineraries and Diving in Canada, but also regions and places spanning several provinces (Atlantic Canada, Prairies, Northern Canada, Rocky Mountains (Canada), National Capital Region, Lloydminster, Cypress Hills, Wood Buffalo, Four Corners, Pimachiowin Aki) and LGBT Toronto, which should be Ontario. They all pass every province filter for now.
   - **Region:** any name in an article's region path (provinces, regions, cities, parks; an article's own title is the last element). The input is matched to the stored spellings in any case or accents ("montreal" finds Montréal), then compared exactly with `region_path && names`; a name that matches nothing raises `InvalidRequest("unknown region")` instead of returning nothing. National pages sit only under Canada, so any region filter but `Canada` drops them.
   - **Listing types:** `listing_type = ANY(types)`, which keeps listings only.
   - **Distance:** haversine (Earth radius 6,371 km) from a listing's own coordinates, else its article's `{{geo}}` point. Text chunks never have their own, so they use the article's point: a city's centre, but also the centre of a region, a large park or Canada itself, so distance is rough for anything bigger than a town. Chunks with no point at all drop out.
6. **Limits and errors.** k is 1 to 20 (default 8); a `near` radius is over 0 and at most 200 km (default 50), wide enough for any "near here" question; questions are at most `MAX_QUESTION_CHARS` = 1,000 characters (MiniLM reads about 254 tokens), and slice 7 imports this constant. Bad input raises `InvalidRequest` (slice 7 returns 422), an unusable database `RetrievalError` (503). Slice 7 catches `InvalidRequest` itself, not `ValueError`: pydantic's `ValidationError` is also a `ValueError`, and one raised by a bad stored row is a data fault, not the user's input. Both carry fixed messages that never contain the question, so they are safe to log ([0009](0009-session-history-and-privacy.md)). The question itself never reaches SQL; only its vector does.
7. **No filter indexes** ([0010](0010-database-schema-and-migrations.md) left them to this slice). `articles` has 1,263 rows; listings are 62% of chunks, too many for a `listing_type` index to help; nothing can index the haversine expression. Measured times below.
8. **Shared names** (`PROVINCES`, `fold`, `province_named`, `ListingType`) move to `travel_guide/vocabulary.py`, so the request path doesn't import from `ingest/`.
9. **Evaluation** (slice 6b; method in [docs/eval/retrieval.md](../eval/retrieval.md)). A fixed question set in `travel_guide/eval/questions.toml`, scored against the loaded database:
   - **Measurement, not a gate.** Nothing in CI runs it: it needs the full loaded database. One pre-set bar, R1 (80% of scored questions hit at 8), says whether retrieval is good enough for slice 7; what to fix after misses is decided from a written reading of each one, not from rules set in advance.
   - **Article-level hits.** A hit is any chunk from an expected article (or its districts) in the top k. Chunk-level expectations would break on every re-chunk.
   - **Expectations from the data first.** Written from the parsed articles before any run and checked against the database (`eval.check`). After a run, Daniel may add a retrieved-only article when he has read it and it covers the topic at the same bar as the original expectations (not a passing mention or a name-only use), and the evidence pattern matches it. Removal only when the article doesn't cover the topic, or as a recorded swap to stay within 8. Each change is recorded with its reason, and both scores are reported, since added titles make the second score partly circular. Expectations are never generated from retrieval results.
   - **Re-run after every reload**, since results depend on the loaded data and recipe.

## Alternatives considered

- **`relaxed_order`** with a re-sorting CTE: faster on very selective filters, but results come back slightly out of order and need an extra query layer; at k ≤ 20 not needed.
- **Exact search whenever a filter is set:** complete and predictable, but 40–60 ms for province or distance filters that the index answers in under 10 ms.
- **Case-insensitive region match in SQL (`lower()`):** misses accents and silently returns nothing for an unknown name.
- **Bounding box before haversine:** no index on coordinates for it to use, and it needs longitude-wrap handling.
- **One HNSW index per province:** multiplies the 83 MB index against Neon's 1 GB.
- **Article type as a stand-in** (only national types for the province-less branch; only city, park and airport text for distance): type says what kind of page it is, not how wide an area it covers. Topics can be about one city, parks can span 45,000 km².
- **Recipe check once per process:** never notices a reload while the process lives.

## Consequences

- No migration and no re-ingest. A change of model or chunking still needs a full reload, and the recipe check refuses a forgotten one.
- One or two round trips per question (setup, search), three with a region, a fallback adds one.
- Measured on the local database (laptop, `work_mem` 4 MB, 2026-12-14), each returning 8 of the rows that exist: unfiltered 3 ms in the database (HNSW); Yukon + eat, region Halifax, Prince Edward Island + sleep about 1 ms (the planner filters first and sorts exactly); near Banff 25 km 6 ms, near Iqaluit 10 km 30 ms (HNSW with iterative scan). Near Tofino 5 km + see has only 7 matching chunks: the index scan stopped at 4 after about 100 ms and the exact fallback found all 7 in about 60 ms. Embedding the question adds about 10–15 ms. Raising `max_scan_tuples` to 40,000 didn't change the Tofino result (the memory limit ends the scan), and `ef_search` 100 gave the same top-8 recall as 40 (0.988 against an exact search, 10 questions).
- Neon's latency and `work_mem` are unmeasured until the backend is deployed (slice 12).
- Multi-province pages pass every province filter, and distance is rough for large areas. If the eval (6b) shows harm, ingest can store a list of provinces per article and a national flag (one re-ingest).
- Activity and season filters wait for slice 5, which waits for 6b.
