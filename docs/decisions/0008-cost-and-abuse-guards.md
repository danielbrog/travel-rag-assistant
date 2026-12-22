# 0008. Access code, daily cap, throttling and budget

- Status: Accepted
- Date: 2026-12-10
- Amended: 2026-12-15 by [0015](0015-answer-endpoint.md) (how the guards are built; the cost bound); 2026-12-16 by [0016](0016-follow-up-search-and-summary.md) (the cost bound); 2026-12-21 (where the spending limit sits); 2026-12-22 (the guide checks it)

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
