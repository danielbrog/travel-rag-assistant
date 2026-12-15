# Retrieval eval: baseline (2026-12-15)

The first scored runs of the retrieval eval ([retrieval.md](retrieval.md) has the method). Run 1 used the expectations as written from the data; run 2 used them after Daniel's review of run 1. Both are reported because the additions in run 2 came from looking at retrieval's results, so its score is partly circular.

## What was measured

| | |
|---|---|
| Data | English Wikivoyage dump of 2026-12-01: 1,263 Canadian articles, 42,387 chunks |
| Ingest recipe | `sentence-transformers/all-MiniLM-L6-v2`, chunker 1 (loaded 2026-12-11) |
| Retrieval | `retrieve(k=8)` as on `main`; k=20 run for diagnosis only |
| Run 1 | commit `d1fbed8`, clean tree, 38 questions |
| Run 2 | the same code plus the question changes below (uncommitted when it ran) |
| Database | local Docker Postgres + pgvector |

## Scores

| | Run 1 | Run 2 |
|---|---|---|
| **R1: scored questions hit at 8** | **26 of 31 (84%): met** | **27 of 31 (87%): met** |
| hit@1 / hit@3 | 22 / 24 | 24 / 25 |
| hit@20 (diagnosis) | 28 | 29 |
| MRR@8 / MRR@20 | 0.75 / 0.76 | 0.80 / 0.81 |
| Regression questions hit at 8 | 4 of 4 | 4 of 4 |

R1 was met before any change to the expectations, so the two runs don't disagree on it.

**Flips from run 1 to run 2:**

- `skiing`: miss → rank 7, only because Apex Mountain Ski Resort was added. The resorts written before the run are still not in the top 20; the miss below stands.
- `dinosaurs`: rank 3 → 1 (Brooks, Parrsboro added).
- `saskatchewan`: rank 5 → 1 (Southeastern Saskatchewan added).

## Changes after run 1

All from Daniel's review of run 1's `added_titles` and `not_found_titles`. Each is also in the question's `notes`.

| Question | Change | Reason |
|---|---|---|
| dinosaurs | + Parrsboro | Dinosaur footprints at Wasson Bluff, a fossil shop |
| dinosaurs | + Brooks | Gateway town to Dinosaur Provincial Park, describes its fossils |
| yukon-northern-lights | + Watson Lake | Northern Lights Centre |
| train-across-canada | + Toronto | Eastern end of the cross-country train |
| saskatchewan | + Southeastern Saskatchewan | A regional overview of the province |
| skiing | + Apex Mountain Ski Resort, − North Vancouver | Apex is a ski resort; swap to stay within 8 (North Vancouver does cover skiing) |
| hot-springs | + Jasper National Park, − Banff | Miette Hot Springs; swap to stay within 8 (Banff does cover its Upper Hot Springs) |

**Looked at and not added:** Tombstone Territorial Park for polar bears (its page says there are none); Keremeos and Similkameen for skiing (only point to Apex); Victoria and Trenton for dinosaurs (one listing each); Langley and Fraser Valley for wine; Thompson-Okanagan and Chilliwack for the train (stops only); Toronto/Midtown for dim sum (no dim sum); Saint Andrews for winter festivals (a garden-lights event). **Left open:** Montreal and Edmonton for winter festivals.

**Kept although missed:** Torngat Mountains National Park (polar bears) covers the topic; retrieval just doesn't find it.

## Misses and their causes

One cause per miss, from the k=20 run and the top 8. Labels: ranked too low (an expected article is in the top 20), name not found (the question names a place and no expected article is in the top 20), activity not found (the same for an activity), bad expectation, other.

| Question | Run 1 | Run 2 | Cause | Reading |
|---|---|---|---|---|
| skiing | miss | 7 | activity not found | None of the resorts written before the run are in the top 20. Short "Do" sections that mention skiing in passing (Keremeos, Canada › Do › Winter, Alberta Rockies) outrank the resort towns' long skiing sections. |
| winter-festivals | miss | miss | ranked too low | Winnipeg 12, Quebec 18, Ottawa 20. The top 8 is festival text, but the Canada page's season sections (Summer, Autumn, Winter) take 3 places, and Ajax Winterfest, Edmonton and Montreal › Festivals take others. Partly a possible bad expectation: Montreal and Edmonton were left open. |
| signal-hill | miss | miss | name not found | "How do I get up to Signal Hill?" returns getting-around text from Calgary and Toronto. St. John's mentions Signal Hill in 10 chunks, none in the top 20: the embedding matches "how do I get up to" and not the name. |
| hopewell-rocks | miss | miss | name not found | "When is the best time to see the Hopewell Rocks?" returns best-time-to-visit text from anywhere (Golden, Gros Morne). Moncton and New Brunswick mention Hopewell in one chunk each. |
| quebec-city-kids | miss | miss | ranked too low | Quebec City is at 9. The Quebec province page, Quebec Region and other Quebec towns' "Do" sections fill the top 8. |

**Pattern:** the two "name not found" misses are questions where a proper noun carries the meaning and the rest of the question is generic. MiniLM weighs the generic part. The skiing miss is the same in reverse: a short mention scores higher than a long section. Both point to keyword matching (hybrid search) or a reranker as the first fixes to try.

## Other observations

- **Crowding:** the top 8 holds 5.4 distinct articles on average (5.1 counting districts with their city), the top 20 holds 12.3. Broad questions show it most: the Canada page takes 3 of winter-festivals' 8.
- **Out of scope:** top similarity 0.53 (New York), 0.64 (London pubs), 0.54 (Alaska) against 0.38–0.79 for scored questions (median 0.66). Similarity alone can't tell an uncovered question from a covered one.
- **Latency (local, not the deployed app):** median 97 ms and 47 ms, slowest 136 ms and 189 ms for the k=8 call, embedding included. The two runs differ by machine noise.

## Notes on slice 6's "Later" items

- **Pages with no province under a province filter:** the one province-filtered question (`nova-scotia-maritime-museums`) had 1 such chunk in its top 8, and still hit at 1. No harm seen; the per-article provinces list stays unneeded for now.
- **Exact fallback:** no filtered question returned fewer than 8 chunks, so the exact search never ran. Materializing only id and similarity can wait.
- **Rough distance:** both `near` questions hit at 1 (Banff 25 km, Niagara 20 km).
- **Ranking work (hybrid, rerank, per-article diversity):** the misses above are the evidence for it; what to try first is Daniel's call.
