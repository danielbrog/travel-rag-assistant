from typing import Any

import psycopg

from travel_guide.config import get_settings


def connect(url: str | None = None, **kwargs: Any) -> psycopg.Connection:
    """Open a sync connection to Postgres (default: DATABASE_URL from settings).

    Prepared statements are off by default: Neon's pooled URL goes through PgBouncer in
    transaction mode, where they need extra server support, and at this query volume they save
    nothing. The 10-second connect timeout stops a wrong URL from hanging; Neon waking from idle
    takes a few seconds. Callers may override either.
    """
    options = {"prepare_threshold": None, "connect_timeout": 10} | kwargs
    return psycopg.connect(url or get_settings().database_url, **options)
