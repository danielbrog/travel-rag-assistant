# Test fixtures

`selection_sample.xml` and `parse_sample.xml` follow the shape of a MediaWiki XML export (the
Wikivoyage dump), but their text is original and invented for these tests. No Wikivoyage prose
is copied, so the fixtures are covered by the project's MIT licence. The only real names are the
ones the logic depends on: `Canada`, `Atlantic Canada`, `Nova Scotia` and `Quebec`. The towns,
parks and regions are made up.

If real Wikivoyage text is ever added here, list each file with its source article URLs and the
changes made, mark it as CC BY-SA 4.0 (https://creativecommons.org/licenses/by-sa/4.0/), and add a
note to the root README and `LICENSE`.

`embedding_snapshot.json` holds the vectors all-MiniLM-L6-v2 gives for a few invented texts
(ADR 0013). `tests/test_embeddings.py` fails when fastembed or the model files change them.
Regenerate it with `uv run python tests/make_embedding_snapshot.py`, only when that change is
wanted: it means re-embedding every chunk.
