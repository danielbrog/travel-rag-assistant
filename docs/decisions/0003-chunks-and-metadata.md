# 0003. Text and listing chunks with metadata filters

- Status: Accepted
- Date: 2026-12-10

## Context

Users ask both open-ended questions ("where should I go in winter?") and specific ones ("good seafood in Halifax?"), and the assistant offers to narrow broad answers by province or interest. Wikivoyage articles contain prose plus structured listings (name, address, coordinates, price, hours) for places to see, eat and sleep.

## Decision

- **Text chunks:** article prose split by section, then into about 200 tokens with about 30 tokens of overlap. MiniLM reads only the first 256 tokens of any input, so longer chunks would be partly invisible to search; smaller chunks also make citations more precise.
- **Listing chunks:** each listing rendered as one short readable paragraph and embedded like prose. Price and hours stay as text for the model to read; they are not parsed into structured fields.
- **Metadata from the source:** chunk kind, listing type, article and section, region path and province, article type and quality, coordinates, last-edited date.
- **Inferred metadata:** `activities` (a fixed vocabulary of 25, listed in `CLAUDE.md`; about 15–30 keeps tags distinct enough to guess reliably) and `seasons`, tagged during ingestion from section names where they are clear (`Do › Winter sports` → skiing) and by embedding similarity against short label descriptions, with a sample spot-checked by hand.
- Retrieval combines vector similarity with optional metadata filters (province, region, activity, season, listing type, distance).

## Alternatives considered

- **Prose only:** loses the specific places users most often ask about.
- **Fully structured listings** (parsed prices and hours queried with SQL): reliable numeric filters, but much more parsing and a second retrieval path. Kept as a stretch goal.
- **Tagging with an LLM:** more accurate, but a per-run cost; used only if similarity tagging proves inaccurate.

## Consequences

- One retrieval path serves both kinds of question, and citations can point to a specific place.
- Hard numeric constraints ("under $20") are not reliable yet; the model can only filter among retrieved results.
- Chunk size is tuned with the evaluation set; changing it means a re-ingest.
- Filters can return nothing (an activity no chunk is tagged with); retrieval must handle that gracefully.
