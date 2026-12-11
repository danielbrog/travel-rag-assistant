# 0012. Parsing articles into a JSONL file

- Status: Accepted
- Date: 2026-12-11

## Context

[0011](0011-ingest-dump-and-canada-selection.md) selects the Canadian articles from the dump (1,263 on the 2026-12-01 dump). Each one is raw wikitext: headings, links, formatting and templates. Some templates hold the facts travellers need (listings, region descriptions, distances, temperatures, place names); most draw maps, banners or navigation boxes. Slice 4 cuts the text into chunks and embeds them, and chunk size is tuned against the evaluation set ([0003](0003-chunks-and-metadata.md)), so the text will be re-chunked many times.

## Decision

1. **Parse once into a JSONL file, then chunk.** `python -m travel_guide.ingest.parse` writes `data/processed/articles.jsonl`, one article per line (`backend/src/travel_guide/ingest/models.py`). Re-chunking reads that file instead of the 130 MB dump. The file is a cache that can be rebuilt at any time, so it isn't committed; it is written to a temporary file first and swapped in, so a failed run never leaves half a file.
2. **Section model.** An article is a list of sections in page order. Each has a heading path (`["Do", "Winter sports"]`); the text before the first heading is the lead, with an empty path. Sections don't overlap: a section's text never includes its subsections' text. Listings are kept apart from the prose, each in the section where it appears. Sections with neither text nor listings are left out.
3. **Cleaning policy: drop templates unless a rule keeps them.** Links keep their visible words (a `[[Page#Section]]` link with no label keeps just the page name); formatting, comments, list markers, file and category links, footnotes (`<ref>`), image galleries and map data are removed. Templates are dropped by default because most are maps, banners and navigation. A short list of rules in `wikitext.py` turns the useful ones into text (region and destination descriptions, distances and temperatures in metric units, inline place names, airport codes, phone numbers, tables as one line per row). A new template worth keeping is one line in that list.
4. **Listing types include `go`.** Transport listings (`{{go}}`: stations, airports, bus lines) are kept as their own type alongside see, do, buy, eat, drink, sleep and listing. No schema change is needed: `chunks.listing_type` has no CHECK constraint, and vocabularies are validated in Python ([0010](0010-database-schema-and-migrations.md)). The column comment in the applied `0001` migration predates `go` and is left as it is, because applied migrations are never edited.
5. **Any error stops the run and names the article.** There's no skip list and no failure threshold. This doesn't contradict 0010's rule that one unexpected Wikivoyage value mustn't fail a batch: wikitext can't produce an invalid value here, because an unknown listing type becomes `listing`, quality only comes from four fixed words (the old status templates `{{informative…}}` and `{{useable…}}` redirect to `{{usable…}}` and are read as usable) and the article type is free text. So an error means a bug or a corrupt dump, and skipping the article would leave a silent hole in the guide.
6. **Parsed text is untrusted data.** Anyone can edit Wikivoyage. A listing's `url` is kept only if it starts with `http://` or `https://`, and all parsed text must stay clearly delimited in prompts.
7. **No metadata file or parser version.** The atomic write already guarantees the file is whole, the summary prints the counts, and slice 4's `ingest_recipes` row records the chunker version, bumped by hand when parsing or chunking changes.
8. **What slice 4 can rely on:**
   - Load each line with `Article.model_validate_json`. `Article.title` is the normalised title and fills the unique `articles.title` column; the other non-section fields match the `articles` columns one to one.
   - The lead section (empty path) is cited as the article alone, with `chunks.section` NULL. Other sections are cited as their path joined with ` › `.
   - Each line of `Section.text` is one paragraph or list item, so chunking splits on lines first.
   - Two sections can share a path (Wikivoyage allows repeated headings), so chunk keys use the section's position in the list, not its path.
   - Listing text fields are cleaned like prose and fit on one line.
   - There's one `source_url` per article, with no section anchor.

## Alternatives considered

- **Chunk straight from the dump:** one step fewer, but every chunking experiment would re-read and re-parse the dump.
- **mwparserfromhell's `strip_code()`:** it drops every template, losing distances, place names and region descriptions mid-sentence. It also keeps the contents of map tags and leaves list markers behind. Rendering node by node keeps exactly what the rules choose.
- **Skip articles that fail, up to a threshold:** hides parser bugs as missing coverage.
- **A metadata file with the dump date and a parser version:** duplicates what the atomic write and the recipe version already cover.

## Consequences

- The guide can quote distances, temperatures, region overviews and destination lists that `strip_code()` would have lost.
- A few listings are transport (`go`); retrieval can filter on `listing_type` when that matters.
- A small amount of broken wikitext in Wikivoyage itself (unclosed links or templates) can leave stray markup in the text; it is copied as written.
- Changing a rule means re-running parse, then re-chunking and re-embedding.
