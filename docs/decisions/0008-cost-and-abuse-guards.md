# 0008. Access code, daily cap, throttling and budget

- Status: Accepted
- Date: 2026-12-10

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

## Consequences

- The worst case is the demo reaching its daily limit, not an unexpected bill.
- One visitor with the access code can use up the day's questions for everyone; that is accepted.
- A leaked or published code is acceptable, because the cap and spending limits bound the cost.
- Requests rejected by the code, the throttle or the cap never reach Claude.
