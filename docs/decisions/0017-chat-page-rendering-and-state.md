# 0017. Chat page: rendering answers, state and errors

- Status: Accepted
- Date: 2026-12-17
- Amended: 2026-12-29 (the code check after Continue)

## Context

The chat page shows text written by Claude from Wikivoyage chunks, which is visitor-influenced and must never become HTML ([0015](0015-answer-endpoint.md)). It also holds the conversation state the stateless backend needs back with each question ([0016](0016-follow-up-search-and-summary.md)), and it has to turn the endpoint's errors, and API Gateway's, into something a visitor can act on.

## Decision

1. **No markdown library.** A small parser (`chat/answer-parser.ts`) turns an answer into data: paragraphs, bullet and numbered lists, bold text, and `[n]` markers. Templates render it with text bindings only, so there is no `innerHTML` and no `bypassSecurityTrust*`. Anything else (headings, links, tags) shows as literal text. The prompt only asks for short lists and bold, and the backend already strips links and images.
2. **Only `[n]` becomes a link**, and only when `citations[n-1]` exists and its URL starts with `https://en.wikivoyage.org/`. Links open in a new tab with `rel="noopener noreferrer"` and say so to screen readers. Citation fields are plain text. The sources list under each answer (folded by default) follows the same rule: the article name links only to a Wikivoyage URL, and the last-edited date is shown in UTC so it never shifts a day. The `quote` field isn't shown yet.
3. **Everything is held in memory.** The turns, the `summary` and `suggested_question` from the last reply, and the access code live in one service's signals. A reload or "New chat" forgets them (the code survives "New chat" but not a reload). The latest answer shows its suggestion as a button; a click sends it as the next question, and `suggested_question` is then left out of the request, because the backend would otherwise run a duplicate "suggestion + question" search ([0016](0016-follow-up-search-and-summary.md)). An answer with `truncated` gets a quiet "cut short" note. Nothing goes to `localStorage`, `sessionStorage` or cookies ([0009](0009-session-history-and-privacy.md)). The `summary` is never shown.
4. **History** is the last 3 answered exchanges, oldest first; failed questions are left out, and so is a broad question a province chip replaced (point 7). A failed question keeps the summary and suggestion, so "Try again" sends the same context.
5. **Errors map to fixed messages**, never the server's own text:

   | Reply | Shown | Try again |
   |---|---|---|
   | 401 | The code field comes back with "That access code didn't work"; the question returns to the box | (re-enter code) |
   | 429 `daily_limit` | "Today's question limit has been reached. It resets at midnight UTC." | No |
   | 429 or 5xx with no `code` (API Gateway throttle, CloudFront error page) | "The guide has been used a lot recently. Try again soon." | Yes |
   | 503 with a code, 500 `server_error`, or a 200 that isn't a reply | "The guide isn't available right now." | Yes |
   | 422 | "That question couldn't be sent. Try rewording it." | No: a retry would send the same request |
   | No reply in 28 seconds | "The answer took too long." | Yes |
   | No connection | "Couldn't reach the guide." | Yes |

   There are no automatic retries: each try may use one of the day's questions.
6. **One question at a time.** Send is disabled while an answer is on its way, and the box takes at most 1,000 characters.
7. **Province chips are one-shot.** When the latest answer spans two or more provinces and has no suggestion (a suggestion is then the only offer), it shows "For a more accurate answer, focus on one province:" and a chip per province. A click asks the same question again with " in <Province>" before its ending punctuation, plus `province` in the request; the text stays as it was if it already names the province or would pass 1,000 characters. The broad turn stays on screen but leaves `history` once the narrowed question answers from sources (it stays if that question fails or the province has nothing to cite), the narrowed turn shows no chips, "Try again" resends it with its province, and later questions carry no province (Daniel, 2026-12-17/18).

## Alternatives considered

- **`marked` with DOMPurify:** about 40–50 KB for features the prompt doesn't use, and it needs `innerHTML`, where one sanitizer setting decides whether model output can make links or images.
- **Keeping the access code in `sessionStorage`:** survives a reload, but the chat itself doesn't, so asking again with an empty page is consistent. Chosen by Daniel, 2026-12-17.
- **Automatic retry on 5xx:** could spend a visitor's share of the daily cap without them asking.

## Consequences

- Markdown the parser doesn't know (`#` headings, `_italics_`) shows its characters. If answers use it, extend the parser rather than switching to HTML.
- A CloudFront 502 or 504 shows the "used a lot recently" message, as the contract says; slices 11 and 12 should check CloudFront errors carry no `code`.
- A narrowed question can read a little oddly ("what's the weather in Yukon"); the province filter does the real narrowing. A visitor who wants a province for every question has to say so each time; a sticky filter is a later option.

## Amendment (2026-12-29): the code check after Continue

The page can't tell a good code from a wrong one until the server says so, and a visitor's first question used to pay for waking the guide (the database and the Claude sign-in) on top of its answer. So each Continue with a code that can go in a header now sends one `POST /api/warmdb` with it (no body, 28 s like a question, no retries; a newer code cancels the older check). It checks the code and wakes the guide without taking a place in the daily cap ([0005](0005-serverless-deployment.md), [0008](0008-cost-and-abuse-guards.md)).

- While it runs, "Checking code…" shows under the box, which stays usable. A question sent meanwhile shows as pending and waits for the check, at most 20 s, then goes; so it reaches a guide that is already awake, and a wrong code costs it nothing.
- After 2 s of waiting, a second line, "Waking up the guide…", shows under the question's "Looking through the guide…" (both stay; the extra line is always on the page, empty until then, so screen readers announce it). It goes when the question leaves. The wait is mostly Neon waking (up to about 5.5 s in the logs, [0005](0005-serverless-deployment.md)).
- **200:** "Checking code…" goes and a waiting question is sent.
- **401:** the code field comes back with "That access code didn't work". A waiting question is taken off the screen and put back in the box, in place of anything typed since (Daniel, 2026-12-29). If the visitor was typing, the box stays usable and keeps the cursor, so a late reply never moves it; Send stays off until a good code. Otherwise the code field takes the focus, as after a refused question.
- **429 `daily_limit`:** the limit message shows under the box until a question goes out; a waiting question fails with that message instead of being sent.
- **Anything else** (a 503, the throttle, no connection, a timeout): ignored; a waiting question is sent and gets its own answer.
- A question already sent (after the 20 s) gets its own answer; a later reply from the check changes nothing.
- "New chat" drops a waiting question; the check keeps running. "Try again" does nothing while the code field is showing, so the failed question stays on screen.
