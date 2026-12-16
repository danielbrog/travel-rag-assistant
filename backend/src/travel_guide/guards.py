"""Cost guards for the answer route (ADR 0008, 0015): the access code and the daily cap."""

import hmac
from datetime import date

import psycopg

# One statement, so concurrent requests can't both take the last place. The day is UTC, computed
# by the database. A cap of 0 inserts nothing, so every question is refused.
_RESERVE = """
INSERT INTO daily_usage AS u (day, questions)
SELECT (now() AT TIME ZONE 'UTC')::date, 1 WHERE %(cap)s > 0
ON CONFLICT (day) DO UPDATE SET questions = u.questions + 1 WHERE u.questions < %(cap)s
RETURNING u.day"""

# Gives back the place taken on the day it was counted, never below 0.
_REFUND = "UPDATE daily_usage SET questions = questions - 1 WHERE day = %s AND questions > 0"


def access_code_ok(sent: str | None, expected: str) -> bool:
    """Compared in constant time, as bytes (compare_digest refuses non-ASCII str)."""
    return sent is not None and hmac.compare_digest(sent.encode(), expected.encode())


def reserve(conn: psycopg.Connection, cap: int) -> date | None:
    """Count one question against today's cap. The day counted, or None when the cap is reached."""
    row = conn.execute(_RESERVE, {"cap": cap}).fetchone()
    return row[0] if row else None


def refund(conn: psycopg.Connection, day: date) -> None:
    """Give a place back after a failure that happened before Claude answered."""
    conn.execute(_REFUND, (day,))
