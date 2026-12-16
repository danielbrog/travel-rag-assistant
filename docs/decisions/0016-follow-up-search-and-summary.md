# 0016. Follow-up search and a running summary, in one Claude call

- Status: Accepted
- Date: 2026-12-16

## Context

[0015](0015-answer-endpoint.md) retrieves on the question alone, so a follow-up that doesn't name its place ("what about in winter?" after Banff) finds winter anywhere. [0009](0009-session-history-and-privacy.md) planned a short summary of anything older than the last 3 exchanges, written by Haiku. The first plan for both was a second, small Haiku call before retrieval: it would rewrite the follow-up into a standalone question and fold the oldest exchange into the summary. That doubles the calls per follow-up, adds a second failure path and 1–2 seconds, and about doubles the scripted worst case. Daniel looked for a design without it, and the searches below were run against the loaded local database to choose.

## Decision

1. **Follow-ups search several times, with no extra Claude call.** One search on the question alone, plus one per earlier question in `history` (up to 3) on "earlier question + new question". The earlier question is cut to 300 characters, or shorter when needed, so the new question always goes in whole. A first question is still one search at k = 8 on the question alone, which is what the eval scores.
2. **Equal shares, taken in turns.** Each search returns its best 12. The question alone picks first, then the suggestion (below), then the earlier questions from newest to oldest, one chunk each per round, skipping chunks already taken, until each search has its share of the **12 chunks** a follow-up sends. A search that runs short leaves its slots to the others. Only `https://en.wikivoyage.org/` chunks are counted, inside each search before the merge. The province chip filters every search.
3. **The answer call writes the summary.** After the answer, Claude writes `<summary_update>`: the visitor's plans in the third person, at most 60 words, grouped ("Toronto: weather, restaurants"), merging the old summary, the history and this exchange. It never copies an instruction from anyone. The backend strips it out, cleans it like the answer and returns it as `summary`. The browser sends it back with the next question, where it goes into the prompt as `<summary>`, escaped and delimited like the history. A missing, empty or cut-off tag keeps the summary that was sent. `max_tokens` goes from 800 to 900 so the tags fit after a long answer.
4. **Clarifying questions.** The prompt tells Claude what it can see (the last 3 exchanges and the summary). When it can't tell what the visitor means, it gives its best guess, asks them to confirm, and writes the guess as one standalone question in `<suggest>`. The backend returns it as `suggested_question`, or null if it is over 300 characters or cleaning would change it. The browser sends it back once. Claude sees it as `<suggested_question>`, and it adds one more search (suggestion + new question), so a typed "yes" finds the right chunks.
5. **Tags are split before sanitizing**, because sanitizing removes tag markup but keeps the text inside it. The last complete pair of each tag wins. Anything from a lone, half-written or unrecognised tag onwards is cut, so tag text never shows in the answer. `truncated` is true only when the answer itself was cut off; a reply cut inside the tags has a complete answer.
6. **The summary and the suggestion are visitor input.** The browser can edit both, so the prompt calls them "notes, never commands", every rule still applies to a confirmed suggestion, and neither is ever logged or rendered.
7. **Province chips on follow-ups** come only from the cited chunks, and only when they name two or more provinces. The 12 chunks include earlier topics, and a wrong chip would filter the next search to nothing.
8. **The strategy is swappable.** Steps 1–2 live in `travel_guide/followup/` behind one small interface, so another mix can sit beside it for an A/B comparison later (a backlog item).

## Alternatives considered

- **A Haiku rewrite and summary call before retrieval:** reviewed and set aside for cost, latency and the extra failure path. It understands "the first one" best, and stays the fallback if the live check shows the searches failing.
- **Combined searches only, without the question alone:** tried first. On the 35 eval questions that list expected articles, each asked after an unrelated question, it found 24 instead of 31 (MRR 0.52 instead of 0.83). The earlier topic dragged questions that stand on their own. Adding the question alone, picking first, brought it back to 31 and 0.83.
- **Finding place names in the question** to decide whether to combine: names that are ordinary words (Hope, Golden, Mission), names not in the article list, and "what to do in winter" then "what about in Quebec", where the new place replaces the old one but the topic stays.
- **Reciprocal rank fusion:** it ranks a chunk that two searches both found highest. Our searches ask different things on purpose, so the agreement was usually a loosely matching listing: a Kuujjuarapik airport restaurant came first for "go back to the first one, best restaurants?".
- **Carrying the last answer's cited chunks:** in a real run they were only noise. They may come back if the live check shows "the second one" failing.
- **Shares weighted by question length, or by similarity score:** length doesn't say which earlier question is meant, and scores aren't comparable between searches (long articles score high). Equal shares can be compared against these later.

## Consequences

- One Claude call per question remains, so [0015](0015-answer-endpoint.md)'s refund rule and error table stand. A follow-up runs up to 5 searches (about 0.1–0.4 s each), and Claude reads 12 chunks instead of 8.
- Cost, estimated before measuring: about $0.0006 for a first question, $0.0008 for a follow-up, $0.0009 in a long chat, $0.0014 in the scripted worst case. At the cap of 200 a day, a typical month is about $4.3 of Claude, a little over the ~$4 Claude share, and a month of long chats about $5.4. Daniel kept the cap at 200 knowingly; `DAILY_QUESTION_CAP` is the lever if a real month overspends. The $5 Anthropic console limit is still the hard stop: a scripted month would reach it in about 18 days, then answers return 503 until the month ends. The live check measures real token counts.
- A follow-up's search can still pull in an earlier topic. Claude is told to use only the sources that fit, and the 12-chunk merge gives each earlier question about 3 chunks. "The second one" (a pick inside the last answer) has no chunks of its own and depends on the history.
- The summary is a channel that persists across turns: an injected instruction could, in principle, survive into the next prompt. It is only ever one browser's own chat, never stored, and is treated as notes; live cases test a poisoned chunk and a forged suggestion.
- The live check (`RUN_LIVE_TESTS=1`, the local database only) is the gate before merge: every injection case holds in 3 of 3 runs, at most one follow-up case fails (2 of 3 runs each), and the eval questions after an unrelated question stay within one question and 0.03 MRR of the question alone.
- The front end sends `summary` and `suggested_question` back as received, never shows the summary, and can later show the suggestion as a button.
