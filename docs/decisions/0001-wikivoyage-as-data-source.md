# 0001. Wikivoyage as the data source

- Status: Accepted
- Date: 2026-12-10

## Context

The assistant answers travel questions about Canada with cited sources, so it needs a large, well-structured body of travel text that may legally be stored, chunked and quoted.

## Decision

Use the English Wikivoyage monthly database dump, filtered to articles under Canada. Text only, no images. The app answers in English only.

- Wikivoyage text is licensed CC BY-SA 4.0, which allows reuse in an application with attribution and share-alike for the text itself.
- Articles follow a consistent structure (See, Do, Eat, Sleep, Get around), which makes for clean sections and citations.
- The dump is the published way to get bulk data, so the live site is never scraped.

## Alternatives considered

- **Scraping review or booking sites:** usually forbidden by their terms, and the data is noisy.
- **Adding French Wikivoyage:** fits a bilingual country, but doubles ingestion and evaluation, and answers in French couldn't be checked in-house. A possible later addition.
- **Government tourism sites:** authoritative but inconsistent in structure and licensing across provinces.

## Consequences

- Every answer links to its source article, and the README and app footer credit Wikivoyage (CC BY-SA 4.0). The project's own code is MIT.
- Volunteer-written content varies in depth and freshness, so article quality and last-edited date are kept as metadata (see [0003](0003-chunks-and-metadata.md)).
- Wikivoyage text is editable by anyone, so retrieved text is treated as data, never as instructions to the model.
- Refreshing the data means re-running ingestion on a newer dump.
