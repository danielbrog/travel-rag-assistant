# Retrieval eval

How well does retrieval find the right parts of the guide? The eval answers that with a fixed set of questions, each with the articles a good answer should draw on, run against the loaded database. It measures; it doesn't block anything. The decisions behind it are in [ADR 0014](../decisions/0014-retrieval-query-and-filters.md) (Evaluation).

## The questions

`backend/src/travel_guide/eval/questions.toml` (`test_eval_questions.py` pins these counts; `eval.check` prints them):

| Group | Count | Counts toward R1 |
|---|---|---|
| scored | 31 | yes |
| regression | 4 | no: slice 4's weak hand-run questions (Cabot Trail, Toronto in the rain, Yukon northern lights, Jasper hikes), kept to see whether later changes fix them |
| out of scope | 3 | no: not Canada (New York, London in England, Alaska). No expectations; the run shows only how similar their best chunk is, compared with real questions |

The scored questions cover activities, seasons, practical questions, informal phrasing, named places (8), places, provinces, Canada-wide topics, filtered questions (province, region, listing type) and "near" questions.

Each question has:

- `question`: in a user's own words, not copied from an article; copied wording makes the test too easy.
- `expect_titles`: the articles a good answer should draw on, at most 8 (the chunks the app sends). Narrow questions list 1 to 3; broad ones list every article that really covers the topic, not a passing mention. "Toronto" also matches its districts ("Toronto/Yonge-Dundas").
- `evidence`: a pattern (case ignored, whole words with `\b`) each expected article must contain, so an expectation can't name an article that never mentions the topic.
- `expect_listing` (named places): a pattern for the listing of the place itself.
- filters, when the question has them, and `notes` on why these articles and not others.
- `id`: stable. Slice 9 reuses the file and adds its own fields.

## How expectations are written

From the parsed articles (`data/processed/articles.jsonl`), **before any retrieval run**:

1. Write the question first, in a user's words.
2. Find every article that mentions the topic, and where (which sections, which listings).
3. Pick at most 8 by reading why each mentions it: the places a good answer would cite. Leave out pages that only use the word (the "Polar Bear Express" train), only warn about it, or are too broad to be *the* answer (the Canada page).
4. Write the evidence pattern and the notes.
5. `python -m travel_guide.eval.check` confirms every title, region, listing and evidence pattern against the database, and that each expected article can pass the question's own filters.

**After a run** (Daniel, 2026-12-15), through the review file's `changed_titles`:

- **Add** a retrieved-only article only after reading it, and only if it covers the topic at the same bar as the original expectations: not a passing mention, a negation ("there are no polar bears here") or a name-only use. Its text must match the evidence pattern.
- **Remove** an article only if it turns out not to cover the topic, never because retrieval missed it; or to make room under the cap of 8 for a better one (a swap), which is recorded as a swap.
- Every change is recorded with its reason in the question's notes and in the baseline doc, and both scores (before and after the changes) are reported. Expectations are never generated from retrieval results.

## Scoring

A question is a **hit at k** when at least one of its top k chunks comes from an expected article. Each question is retrieved twice:

- **k = 8, exactly as the app calls it:** the official run. hit@1, hit@3 and hit@8, MRR@8 (the average of 1 / rank of the first expected chunk; 0 when none is in the 8) and the diff come from it, and so does R1.
- **k = 20, for diagnosis only:** hit@20, MRR@20, and where each missed article ranks ("rank 12 in 20" means ranked too low; "not in 20" means not found). It never changes the score.

Distinct articles in the top 8 and top 20 are counted two ways: by exact title, and with districts counted with their city ("Toronto/Chinatown" with "Toronto"). A low count means a few articles crowd out the rest.

**R1, set before the first run (Daniel, 2026-12-14):** if at least 80% of the scored questions (25 of 31) are a hit at 8, retrieval is good enough to build the answer endpoint on (slice 7). The bar may be raised later. Whatever the result, every miss gets a one-line cause in the baseline doc (ranked too low, name not found, activity not found, bad expectation), and what to fix next is decided from that reading.

## Running it

From `backend/`, against the loaded local database:

```powershell
$env:DATABASE_URL = "postgresql://travel@127.0.0.1:5432/travel"
uv run python -m travel_guide.eval.check
```

`check` prints which database it read (local or remote), the ingest recipe and the counts, then every problem with the questions, and exits 1 if there are any.

Then the scoring run:

```powershell
uv run python -m travel_guide.eval.retrieval --output ../data/processed/eval-run.txt
```

Without `--output` the report goes to the console; with it, Python writes it as UTF-8 (a shell redirect can garble `›` and accents on Windows). `data/processed/` is outside git. It runs `check` first and stops on any problem, prints the commit it ran on, then a block per question:

- the official rank (or `-`), the number of chunks and the time of the k = 8 call;
- the top 3 chunks as similarity, article › section;
- **in both:** expected articles that came back; **added:** articles that came back but aren't expected (`(no province)` marks pages with no province); **not found:** expected articles that didn't, with their rank in the k = 20 run;
- for questions with a filter, whether fewer than 8 chunks passed it (then the exact search ran), and for province filters how many of the 8 chunks come from pages with no province.

Then the summaries for the scored and regression groups, the R1 line, the out-of-scope questions' top similarity beside the scored questions' spread, and the median and slowest time. Times are from this machine, not the deployed app. The run exits 0 whatever the scores; it exits 1 only when the check fails, the database errors, or the review or report file can't be written (fix it and run again: a run takes seconds).

It also writes a **review file** (default `data/processed/eval-review.toml`, outside git; `--review PATH` to change it): for each question its expected titles, `added_titles`, `not_found_titles` and an empty `changed_titles`. To change the expected articles, put `"+Title"` (add) or `"-Title"` (remove) in `changed_titles`; Claude applies them to `questions.toml` and the next run scores the new lists. The first runs and their results are in [retrieval-baseline.md](retrieval-baseline.md). Re-run the eval after any reload of the database.

## Follow-ups

The live check ([development guide](../development.md#the-live-check), [ADR 0016](../decisions/0016-follow-up-search-and-summary.md)) asks each question that lists expected articles after an unrelated question (a Banff, Vancouver or Toronto one from another province) and scores the first 8 chunks of the follow-up merge against the question alone. First run (2026-12-16, 2026-12-01 dump): combined searches only found 24 of 35 (MRR 0.52) against 31 of 35 (0.83) for the question alone; with the question alone added as the first search, 31 of 35 (0.83), the same as without the earlier question.

