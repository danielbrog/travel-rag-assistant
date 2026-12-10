-- First schema (ADR 0010). SQL enforces structure only; vocabularies (listing types,
-- article quality, activities, seasons) are validated in Python at ingest.
-- The HNSW vector index is built by ingest after the bulk load (slice 4), not here.

CREATE EXTENSION IF NOT EXISTS vector;

-- Which embedding model and chunking rules built a chunk, so old and new vectors never mix
-- unnoticed. One row per combination.
CREATE TABLE ingest_recipes (
    id              smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    embedding_model text NOT NULL,        -- e.g. 'sentence-transformers/all-MiniLM-L6-v2'
    chunker_version text NOT NULL,        -- bumped by hand when chunking rules change
    created_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (embedding_model, chunker_version)
);

-- One row per Wikivoyage article; facts shared by all of its chunks.
CREATE TABLE articles (
    id              integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    title           text NOT NULL UNIQUE,
    source_url      text NOT NULL,
    region_path     text[] NOT NULL DEFAULT '{}',  -- {Canada,Ontario,Eastern Ontario,Ottawa}
    province        text,
    article_type    text,                          -- city, region, park, itinerary, topic...
    article_quality text,                          -- outline, usable, guide, star
    lat             double precision,              -- from the article's {{geo}}
    lon             double precision,
    last_edited     timestamptz NOT NULL,
    CHECK ((lat IS NULL) = (lon IS NULL))
);

-- One row per searchable piece: a slice of article prose or a single listing.
CREATE TABLE chunks (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    chunk_key    text NOT NULL UNIQUE,             -- stable id for upserts; format set in slice 4
    article_id   integer NOT NULL REFERENCES articles (id) ON DELETE CASCADE,
    recipe_id    smallint NOT NULL REFERENCES ingest_recipes (id),
    chunk_kind   text NOT NULL CHECK (chunk_kind IN ('text', 'listing')),
    listing_type text,                             -- see, do, buy, eat, drink, sleep, listing
    listing_name text,                             -- listings only; a few have no name
    section      text,                             -- e.g. 'Do › Winter sports'
    lat          double precision,                 -- a listing's own coordinates
    lon          double precision,
    activities   text[] NOT NULL DEFAULT '{}',
    seasons      text[] NOT NULL DEFAULT '{}',
    content      text NOT NULL,
    embedding    vector(384) NOT NULL,             -- all-MiniLM-L6-v2
    ingested_at  timestamptz NOT NULL DEFAULT now(),
    CHECK ((chunk_kind = 'listing') = (listing_type IS NOT NULL)),
    CHECK (chunk_kind = 'listing' OR listing_name IS NULL),
    CHECK ((lat IS NULL) = (lon IS NULL))
);

CREATE INDEX chunks_article_id_idx ON chunks (article_id);
