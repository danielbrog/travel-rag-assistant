# 0008. Access code, daily cap, throttling and budget

- Status: Accepted
- Date: 2026-12-10
- Amended: 2026-12-15 by [0015](0015-answer-endpoint.md) (how the guards are built; the cost bound); 2026-12-16 by [0016](0016-follow-up-search-and-summary.md) (the cost bound); 2026-12-21 (where the spending limit sits); 2026-12-22 (the guide checks it; the throttle and the flood bound; the open warm route); 2026-12-23 (the keep-warm ping; cap memory; CloudFront in front of the API); 2026-12-29 (the warmdb route)

## Context

Every question to the public app calls the Claude API, which is billed per use. Automated traffic or repeated requests could run up the bill. The whole project, Claude included, should cost about $5 a month.

## Decision

Layered guards, all enforced server-side:

1. **Access code:** published in the README and checked by the backend. It deters bots that find the URL; it is not a security control.
2. **Daily question cap:** counted in Postgres and checked before any Claude call; configurable by env var, and resets at midnight UTC. The default (200 a day) is set from current Haiku pricing before launch, so that a month at the cap stays within the budget. When reached, the app shows a "daily demo limit reached" message.
3. **Throttling** in API Gateway for all traffic combined (a steady rate with a small burst). Requests over the limit get an HTTP 429, which the front end shows as "this has been used a lot recently, please try again soon".
4. **Bounded requests:** an input length limit and a fixed `max_tokens`; Claude Haiku by default.
5. **Budget and spending limits:** about $1 a month for AWS and Neon, the rest for Claude. An Anthropic console spending limit is the hard stop for Claude; an AWS Budgets alert fires at $5.

## Alternatives considered

- **Per-visitor throttling:** API Gateway HTTP APIs only throttle in total. Per-visitor limits need a REST API with usage plans or AWS WAF (several dollars a month on its own), or a per-IP counter in the backend. At this scale the total throttle and the daily cap are enough; a backend per-IP limit can be added later if one visitor keeps exhausting the cap.
- **User accounts:** real access control, but far too much friction for a demo.
- **A CAPTCHA:** stops bots, but adds a third-party dependency and friction.
- **No gate:** relies entirely on the cap, which a single bot could exhaust daily.

## Amendment (2026-12-15)

[0015](0015-answer-endpoint.md) builds the guards with the answer route: the access code in the `X-Access-Code` header (401 when wrong), the cap in a `daily_usage` table with an atomic reserve and a refund when a question fails before Claude answers (429 `daily_limit` when reached), at most one Claude call per question with no retries, and a fixed `max_tokens`. Daniel kept the default cap at 200. Measured cost is about $0.0005 a question, so a typical month at the cap (about $3) fits the Claude budget; the worst case, someone scripting every question at the input limits (about $0.0012 each), is about $7, so the Anthropic console spending limit ($5) is what bounds it, not the cap alone. When that limit is reached, answers return 503 until the month ends, and the whole project can reach about $6 that month.

## Amendment (2026-12-16)

[0016](0016-follow-up-search-and-summary.md) sends follow-ups 12 chunks and has the answer call write a summary, still one Claude call per question. Estimated: a typical month at the cap is about $4.3 of Claude, a little over the ~$4 Claude share (about $5.3 for the whole project), and a month of long chats about $5.4. Daniel kept the cap at 200 as a conscious trade; lowering `DAILY_QUESTION_CAP` is the lever if a real month overspends. A scripted month (about $0.0014 a question) would reach the $5 console limit in about 18 days, after which answers return 503 until it resets; the project total stays about $6.

## Consequences

- The worst case is the demo reaching its daily limit, not an unexpected bill.
- One visitor with the access code can use up the day's questions for everyone; that is accepted.
- A leaked or published code is acceptable, because the cap and spending limits bound the cost.
- Requests rejected by the code, the throttle or the cap never reach Claude.

## Amendment (2026-12-21)

With Claude sign-in by federation ([0015](0015-answer-endpoint.md), amendment of the same date), the deployed app's Claude tokens are scoped to the workspace the Claude console's federation rule maps to. The $5 spending limit, the hard stop, must be set on that workspace, and the rule must map to that one workspace only, not all of them; the deployment guide will check both (slice 12d). *Amended 2026-12-22:* it does, in `docs/deployment.md` section 10, step 7 (one workspace, its id matching the function's setting, its $5 limit, the `workspace:inference` scope). Failures before Claude answers, including sign-in failures and requests the time budget turns away, still give their cap place back, and requests that hang still cost only Lambda time, bounded by the API Gateway throttle.

## Amendment (2026-12-22): the throttle and the flood bound

Slice 12d sets the API Gateway throttle at **1 request a second with a burst of 5**, for all visitors together (a token bucket: 5 requests can arrive at once, then one a second). Daniel chose 1 over 2: the cap, not the rate, decides the day's Claude spend, and a lower rate halves what a flood costs in Lambda and Neon work.

A flood pinned at the throttle for a month is about 2.6 million requests. With list prices (Lambda at 1 GB, HTTP API $1 per million requests, after the free tiers), its AWS cost depends on how long each request runs (estimates: AWS applies the throttle best-effort, so a little more can pass):

| Time per request | Month at 1 request/s |
| --- | --- |
| ~5 ms (turned away before the database; slice 12d-4's cap memory) | about $3 |
| 0.1 s | about $3 |
| 0.3 s | about $9 |
| 0.5 s | about $18 |

The cap stops Claude calls, but after the cap is reached each rejected request still connects to Neon until 12d-4 lets each copy remember it. A refund path bypasses that memory too: once the Claude spending limit is reached (about day 18 in a scripted month) or Claude is down, every question fails before Claude answers and gets its cap place back; days 18 to 30 at 1 request a second and 0.5 s each (about 1.1 million requests) cost about $4 if Lambda's free tier is still unused, or about $11 if earlier flooding used it up. Daniel decided the stop command covers that case, with no extra code: `docs/deployment.md` section 11 sets the function's reserved concurrency to 0 (tested when the API is created; an apply lifts it). Whether HTTP APIs bill throttled 429s is unconfirmed, so assume they do: the throttle bounds Lambda and Neon work, not necessarily the API's own bill (a month at 100 requests a second would be about $260). A flood also keeps Neon awake: until 12d-4, every request after the cap still connects, and at 1 request a second the free plan's monthly compute runs out in under about 17 days, taking the app offline for the rest of the month. The stop command covers that, and 12d-4 for the capped requests; the refund path still reaches Neon. The last resort is deleting the API, which a later apply recreates at a new address. The $5 AWS Budgets alert only emails, and can lag hours behind the spending.

## Amendment (2026-12-22): the open warm route

`POST /api/warm` ([0005](0005-serverless-deployment.md)) is open: no access code, no body. The keep-warm ping is a direct Lambda invoke and can't send a header, so requiring the code would break it; the page's code check after Continue uses `POST /api/warmdb` instead (2026-12-29 amendment below). It is safe open because it does no paid work: it never calls Claude, never signs in and never connects to Neon, so it can't spend the Claude budget, take cap places or wake the database. On a warm copy it takes a few tens of milliseconds, less than a question, so a flood of it costs less than the 0.1 s row of the table above. The throttle covers it like any other route.

One case costs more: if SSM hangs or fails, each call on Lambda waits up to about 3 s for the read (failures aren't kept, so every call tries again). A flood pinned at 1 request a second during an SSM outage for a whole month would be about $130 of Lambda time; the answer route behaves the same way (its access code is published), so this is the bound for both routes. It needs an SSM outage and a flood at the same time, and Daniel accepted it with no extra code (no remembered failure): the stop command in `docs/deployment.md` section 11 (reserved concurrency 0) is the answer, as for the other floods.

## Amendment (2026-12-23): the keep-warm ping

The keep-warm ping ([0005](0005-serverless-deployment.md)) invokes the function every 5 minutes, about 8,900 times a month. On a warm copy each takes tens of milliseconds; even if every one ran the full 30 s, that is about 268,000 GB-s, inside Lambda's free 400,000 a month. Nothing retries a ping (0 retries, 60 s age on both Scheduler and the function), so a failing app can't multiply them. While the function is stopped (reserved concurrency 0), pings are dropped, not queued, and resume when it is restarted. `keep_warm_enabled = false` only pauses the ping; it is not a stop, and applying it while the function is stopped also lifts the stop, like any apply.

## Amendment (2026-12-23): cap memory

Slice 12d-4 replaces the "until 12d-4" sentences in the flood bound above. When the database refuses a question because the day's cap is full, the copy that asked remembers that day, the database's UTC day from the same statement that refused it. Until the copy's own UTC date moves past it, the copy answers the same 429 `daily_limit` without connecting to Neon (about 5 ms, estimated: the table's first row). The access code (401) and the body check (422) still come first. It only ever refuses, never grants a place, so the cap still binds before any Claude call. Each refusal logs a fixed line, `daily_limit: reached` from the database or `daily_limit: remembered` from the memory, with no question text.

The memory is per copy, so it doesn't cover:

- **A new copy:** it connects once to learn the cap is full (one connection per new copy per day).
- **The refund path:** a question that fails before Claude answers still connects to refund its place; the stop command covers that flood, as above.
- **Requests before the cap:** they reserve a place as before.

Two consequences Daniel accepted (2026-12-23):

- **A refunded place after a copy remembers.** A full count includes questions still in flight; if one of them then fails and refunds, the database has a free place, but a copy that already remembered keeps refusing until midnight UTC. Copies that haven't remembered can still take it. At most the places in flight at that moment are lost, at the end of a day, and Lambda runs at most 10 copies at once on this account.
- **A hand edit to `daily_usage`** (resetting or lowering the count) isn't seen by a copy that remembers. Replace the copies (any change to the function's settings, then `terraform apply`, or a deploy) or wait for midnight UTC. Locally, restart the API.

## Amendment (2026-12-23): CloudFront in front of the API

Slice 12e routes the site's `/api/*` through CloudFront to the API ([0005](0005-serverless-deployment.md)). The guards are unchanged: the access code, the throttle and the daily cap apply to every request, whichever address it came through. The direct API address stays reachable with the same guards, so going around CloudFront skips none of them.

## Amendment (2026-12-29): the warmdb route

`POST /api/warmdb` ([0005](0005-serverless-deployment.md)) requires the access code, like `/api/answer`, takes no place in the daily cap and never sends a message to Claude. A copy that remembers the cap is full answers 429 `daily_limit` without connecting; otherwise it reads today's count, and when that is full it answers 429 `daily_limit` and the copy remembers it, as it does after a refused question. The throttle covers it like any other route.
