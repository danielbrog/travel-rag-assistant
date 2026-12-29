"""Every time limit on the path of one question, in one place, because they must add up.

API Gateway and Lambda each stop a request at 30 s (CloudFront waits 35 s, so the gateway's own
error reaches the caller first), and a request cut off there never reaches the code that refunds
its cap place, so everything below fits inside 30 s
(tests/test_limits.py checks the sums; ADR 0015 amendment of 2026-12-21):

    BEFORE_APP_S                 gateway and cold start, before our code runs     2
    REQUEST_BUDGET_S             from the middleware's clock to Claude's reply   25
      NEON_CONNECT_S               reserve a cap place (Neon may be asleep)      (5)
      AWS_CONNECT_S + AWS_READ_S   first-use SSM read                            (3)
      SIGNIN_RESERVE_S             STS token + token exchange + client load      10
      MIN_CLAUDE_S .. CLAUDE_TIMEOUT_S  Claude writes the answer                  5..12
    RESPONSE_S                   a refund after a failure, then the reply         3
                                                                                ---
                                                                                 30

The steps in brackets aren't reserved: before calling Claude, answer.claude_timeout() checks what
is left of the budget, so a slow step leaves Claude less time, or none (a refunded 503).
"""

# The whole question.
GATEWAY_LIMIT_S = 30.0  # API Gateway and Lambda stop here; CloudFront waits 35 s (infra/cdn.tf)
# Measured in slice 12d (2026-12-22): about 5–6 s before the app on a new copy (Init Duration
# alone 4.75–6.18 s), about 28.5 s once on a never-run image; tens of ms on a warm copy. Kept at
# 2 on purpose until the before_app_ms log lines show what a change should be.
BEFORE_APP_S = 2.0
REQUEST_BUDGET_S = 25.0
RESPONSE_S = 3.0  # covers REFUND_CONNECT_S when a late failure gives the cap place back

# Claude.
CLAUDE_TIMEOUT_S = 12.0  # no retries (ADR 0015)
MIN_CLAUDE_S = 5.0  # less than this left: refunded 503 rather than a call likely cut off
SIGNIN_RESERVE_S = 10.0  # kept back on federation, whether or not a sign-in happens

# The federation token exchange (the SDK's own default would be 30 s).
EXCHANGE_CONNECT_S = 1.0
EXCHANGE_WRITE_S = 1.0
EXCHANGE_READ_S = 3.0

# POST /api/warmdb's sign-in: one Models list request, never retried. It starts only while the
# whole sign-in still fits before REQUEST_BUDGET_S, else it is skipped (the reply is still 200).
MODELS_CONNECT_S = 1.0
MODELS_WRITE_S = 1.0
MODELS_READ_S = 2.0
LATEST_SIGNIN_S = (
    REQUEST_BUDGET_S - SIGNIN_RESERVE_S - (MODELS_CONNECT_S + MODELS_WRITE_S + MODELS_READ_S)
)

# AWS calls (SSM, STS): each at most about 3 s, never retried.
AWS_CONNECT_S = 1
AWS_READ_S = 2

# Lambda's metadata endpoint, for the zone ID (the warm-ups only, not on a question's path).
METADATA_TIMEOUT_S = 1

# Neon.
NEON_CONNECT_S = 5  # the question's connection: Neon may need to wake
REFUND_CONNECT_S = 2  # giving a cap place back, after a failure
