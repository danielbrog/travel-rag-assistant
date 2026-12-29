"""Cost guards for the answer and warmdb routes (ADR 0008, 0015): the access code and the daily
cap."""

import hmac
from collections.abc import Callable
from datetime import UTC, date, datetime

import psycopg

# One statement, so concurrent requests can't both take the last place, and the day returned is
# the one the cap was checked against, taken or not. The day is UTC, computed by the database
# once (now() is fixed for the transaction). A cap of 0 inserts nothing, so every question is
# refused. A second query for the day after a refusal could run after midnight and return the
# next day, which cap memory would then refuse whole.
_RESERVE = """
WITH today AS (SELECT (now() AT TIME ZONE 'UTC')::date AS day),
taken AS (
  INSERT INTO daily_usage AS u (day, questions)
  SELECT day, 1 FROM today WHERE %(cap)s > 0
  ON CONFLICT (day) DO UPDATE SET questions = u.questions + 1 WHERE u.questions < %(cap)s
  RETURNING u.day)
SELECT day, EXISTS (SELECT 1 FROM taken) FROM today"""

# Reads today's count without taking a place: the database's UTC day, and whether the cap is
# full. No row yet today counts as 0; a cap of 0 is always full, as in _RESERVE.
_CAP_STATE = """
WITH today AS (SELECT (now() AT TIME ZONE 'UTC')::date AS day)
SELECT t.day, coalesce(u.questions, 0) >= %(cap)s
FROM today t LEFT JOIN daily_usage u ON u.day = t.day"""

# Gives back the place taken on the day it was counted, never below 0.
_REFUND = "UPDATE daily_usage SET questions = questions - 1 WHERE day = %s AND questions > 0"


def access_code_ok(sent: str | None, expected: str) -> bool:
    """Compared in constant time, as bytes (compare_digest refuses non-ASCII str)."""
    return sent is not None and hmac.compare_digest(sent.encode(), expected.encode())


def reserve(conn: psycopg.Connection, cap: int) -> tuple[date, bool]:
    """Count one question against today's cap: the database's UTC day, and whether it was taken."""
    day, taken = conn.execute(_RESERVE, {"cap": cap}).fetchone()
    return day, taken


def cap_state(conn: psycopg.Connection, cap: int) -> tuple[date, bool]:
    """Today's cap without counting anything: the database's UTC day, and whether it is full."""
    day, full = conn.execute(_CAP_STATE, {"cap": cap}).fetchone()
    return day, full


def refund(conn: psycopg.Connection, day: date) -> None:
    """Give a place back after a failure that happened before Claude answered."""
    conn.execute(_REFUND, (day,))


def _utc_today() -> date:
    return datetime.now(UTC).date()


class CapMemory:
    """This copy saw the cap full (a refused question, or warmdb's read of a full count): refuse
    without the database until the UTC date moves on.

    Per copy (one per app, ADR 0008): other copies still ask the database once. The day kept is
    the database's, compared with this copy's UTC date, so clock skew only shifts the end by the
    skew. Only remembers a full cap, never grants a place.
    """

    def __init__(self, today: Callable[[], date] = _utc_today) -> None:
        self._today = today
        self._day: date | None = None

    def remember(self, day: date) -> None:
        self._day = day

    def is_reached(self) -> bool:
        return self._day is not None and self._day == self._today()
