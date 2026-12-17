# 0015. Answer endpoint: prompt, citations and guards

- Status: Accepted
- Date: 2026-12-15
- Amended: 2026-12-16 by [0016](0016-follow-up-search-and-summary.md) (follow-up retrieval, the summary and suggestion fields, `max_tokens` 900)

## Context

[0014](0014-retrieval-query-and-filters.md) finds the chunks for a question; this slice turns them into an answer. Answers must come only from the guide, cite it (CC BY-SA, [0001](0001-wikivoyage-as-data-source.md)), say when it doesn't cover a question, and decline anything outside travel in Canada. Similarity can't detect "not covered" on its own: out-of-scope questions scored 0.53–0.64 in the retrieval eval, inside the in-scope range (0.38–0.79), so the model decides. The route is public and every question costs money, so the guards from [0008](0008-cost-and-abuse-guards.md) ship with it, and nothing may log question text ([0009](0009-session-history-and-privacy.md)).

## Decision

1. **One route, guards first.** `POST /api/answer`, a sync `def` (psycopg, the ONNX embedder and the Anthropic client all block; FastAPI runs it in its thread pool). Order: access code, body validation, daily cap, retrieval, one Claude call. The guards are in the same change as the route, so no version of it runs without them. It answers 503 `not_configured` until both `ANTHROPIC_API_KEY` and `ACCESS_CODE` are set.
2. **Request and response.** The body is `{question, history, province, summary, suggested_question}`: question 1–1,000 characters; up to 3 earlier exchanges, oldest first, each answer up to 8,000 characters (cut to 4,000 before it reaches Claude, so an answer the app returned never makes the next request fail); `province` only from a narrowing chip; `summary` (up to 1,000 characters) and `suggested_question` (up to 300) are sent back as the last reply returned them ([0016](0016-follow-up-search-and-summary.md)). Unknown fields are refused. The reply is `{answer, citations, provinces, truncated, summary, suggested_question}`. Each citation is `{n, article, section, url, last_edited, kind, listing_name, quote}`, where `quote` is the start of the cited chunk: an excerpt from the cited section, not necessarily the sentence used. `provinces` holds the cited chunks' provinces when there are two or more, else (first questions only) the retrieved ones', for the front end's narrowing chips.
3. **Retrieval** for a first question runs on the question alone, k = 8 (what the eval scored); a follow-up merges several searches into 12 chunks ([0016](0016-follow-up-search-and-summary.md)). Either way it runs on an autocommit connection that is closed before Claude is called, so no Neon connection is held for seconds. A province chip that matches nothing gets a fixed "the guide doesn't have anything on that in this province" reply without calling Claude (and the cap place is given back); with no filter an empty result means the database isn't loaded (503).
4. **One Claude call.** Claude Haiku 5.5 (`ANSWER_MODEL`), thinking disabled, effort low, `max_tokens` 900 (800 before [0016](0016-follow-up-search-and-summary.md) added the summary tags), a 12-second timeout and no retries, so one question is at most one billed call and the worst path stays under the gateway's 30 seconds. The system prompt is one fixed constant in `prompt.py` (in `answer.py` until 2026-12-16), written with Daniel: answer only from the sources, ignore sources that don't fit, give both versions when sources disagree, say what the guide doesn't cover and suggest a question it can answer, decline anything outside travel in Canada in one sentence, warn before visa, entry and high-risk backcountry advice, Canadian English, metric and dollars, under about 250 words.
5. **Layout and injection.** The user message holds `<today>` (the date in Toronto, with the weekday, so "this weekend" works), `<summary>` when there is one, `<history>`, `<suggested_question>` when there is one ([0016](0016-follow-up-search-and-summary.md)), the numbered `<sources>` and the `<question>` last. `<` and `>` in inserted text are escaped so nothing can close a tag, and `[n]` inside guide or visitor text becomes `(n)` so it can't pose as a citation. The prompt treats the question, history, summary and suggested question as a visitor's input: preferences shape the answer, instructions in it are ignored, stated facts are checked against the sources, and the history may have been edited.
6. **Citations: `[n]` markers, checked by the backend.** Claude writes `[n]` after the sentences it took from source n. The backend keeps only markers that name a source it sent, renumbers them by first use, and builds each citation from its own database row, so a title or link in a citation never comes from model text. Only `https://en.wikivoyage.org/` sources are sent at all.
7. **Sanitizing.** Before citations are read, the answer loses markdown images, links (their words stay), reference lines that point at a URL, bare URLs (up to a space, bracket or parenthesis, never their closing punctuation) and anything shaped like an HTML tag, which also takes prose such as "a<b c>". The gap each removal leaves is closed, so "(see https://…)." reads "(see).". The prompt forbids links, but in testing Claude still wrote a Parks Canada URL once, and an injected chunk could ask for a tracking image.
8. **Daily cap** (`DAILY_QUESTION_CAP`, default 200): table `daily_usage(day, questions)`, one row per UTC day, holding only a count. One `INSERT … ON CONFLICT … WHERE questions < cap RETURNING day` statement reserves a place, so concurrent requests can't pass the cap; none left gives 429 `daily_limit`. A failure before Claude replies (database, retrieval, Claude unavailable) gives the place back, once, on the day it was counted, never below 0; after Claude replies the question is spent. If the database can't be reached the request fails (503) without calling Claude.
9. **Access code** in the `X-Access-Code` header (kept apart from the question; headers aren't in access logs), compared in constant time as bytes; wrong or missing gives 401 `access_denied`, checked before the body is validated and before the cap. FastAPI parses the JSON first, so a body that isn't JSON at all gets 422 even with a wrong code; that costs nothing and never reaches the cap or Claude. Use an ASCII code.
10. **Errors** are `{code, message}` with fixed text, never the question or an exception's own message:

    | Cause | Status | code |
    |---|---|---|
    | Wrong or missing access code | 401 | `access_denied` |
    | Bad body | 422 | `invalid_request` |
    | Cap reached | 429 | `daily_limit` |
    | Key or access code not set | 503 | `not_configured` |
    | Database not loaded, or no source found | 503 | `not_ready` |
    | Database unreachable | 503 | `database_unavailable` |
    | Claude unreachable, timed out, 400, 402, 429, 529 or 5xx | 503 | `upstream_unavailable` |
    | Claude 401, 403, 404, an empty reply, anything unexpected | 500 | `server_error` |
    | Unknown path, wrong method | 404, 405 | `not_found`, `method_not_allowed` |

    Claude's 400 counts as unavailable because an exhausted credit balance or spend limit returns it. Anthropic's own 429 is never passed on, so the front end can tell the daily limit (429 with a code) from the API Gateway throttle (429 without one). An answer cut off at `max_tokens` is still a 200, with `truncated: true`.
11. **Logs** hold numbers and class names only: token counts, search and Claude times, the error code and exception class. A catch-all middleware answers anything unexpected with 500 instead of letting Starlette log the exception's message.

## Alternatives considered

- **Anthropic's built-in Citations** (chunks sent as `search_result` blocks; the API returns which block each sentence used, with the quoted text). Chosen first as the way Anthropic intends this pattern, then dropped after a smoke test against the real API: with citations on, Haiku 5.5 thought anyway in 11 of 12 hard cases despite thinking being disabled (250–940 thinking tokens), answers ran 700–1,300 output tokens, a third of hard cases were cut off at 800, and quoted text was spliced into sentences awkwardly. With `[n]` markers and the same settings, 22 calls showed no thinking, 85–490 output tokens and no invalid ids, at about $0.0005 a question instead of $0.0009.
- **JSON structured output with a list of cited ids:** stricter, but more code, a grammar-compile delay, and incompatible with built-in Citations.
- **A similarity threshold for "not covered":** the eval showed the ranges overlap.
- **Retries:** a retry could take the request past 30 seconds and bill a question twice.
- **Searching on the previous question too:** blurs a change of topic ("winter in BC", then "summer in Toronto"). [0016](0016-follow-up-search-and-summary.md) does it anyway, beside a search on the question alone, which keeps topic changes intact.
- **Passing Anthropic's status codes through:** they describe our server's request, not the visitor's; a 400 would tell the visitor their question was invalid.
- **More chunks (k = 12):** the eval found 2 more expected articles going from 8 to 20, so 12 adds noise and cost for little.

## Consequences

- Measured (2026-12-15, local database): input 2,400–3,400 tokens, output 85–490, 0.6–2.5 s per Claude call; about $0.0005 a question, about $3 for a month at the cap. [0016](0016-follow-up-search-and-summary.md) raises this to about $4.3 (estimated), a little over the ~$4 Claude share.
- The worst case is someone scripting every question at the input limits: 3 earlier answers of 4,000 characters each plus a 1,000-character question come to about 7,600 input tokens, and a full 800-token answer, about $0.0012 a question, or about $7 for a month at the cap (about $8.4 with [0016](0016-follow-up-search-and-summary.md)'s bigger prompt). The cap alone doesn't keep that within budget; the Anthropic console spending limit ($5, Daniel's choice) does, and then answers return 503 until the month ends ([0008](0008-cost-and-abuse-guards.md)). With about $1 for AWS and Neon, the whole project can then reach about $6 in such a month.
- The system prompt is the riskiest text here; slice 9's grounding check measures it. The smoke test passed (every off-topic, not-covered and injection case held, all factual answers cited), but showed small slips: an uncited drive time, a URL (stripped).
- One visitor can still use up the day's questions, as [0008](0008-cost-and-abuse-guards.md) accepts.
- The front end must render the answer as text or sanitized markdown with no images, link only the `[n]` markers to `citations[n - 1].url`, and handle 429 and 5xx bodies without a `code` (the gateway's) and a client timeout of about 28 seconds. Citation fields (`article`, `section`, `listing_name`, `quote`) are raw Wikivoyage text: show them as plain text, never as markdown or HTML.
- Cold start (embedder load) and a Neon wake are unmeasured until slice 12. If they bring a request near 25 seconds, shorten the Claude timeout rather than raise Lambda's.
- Slice 7b added follow-up search and the summary without a second call ([0016](0016-follow-up-search-and-summary.md)).
