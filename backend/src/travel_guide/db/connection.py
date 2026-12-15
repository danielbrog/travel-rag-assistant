from typing import Any

import psycopg
from psycopg.conninfo import conninfo_to_dict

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


def is_local(url: str) -> bool:
    """Whether url names this machine (a loopback host or a Unix socket), for "local"/"remote"."""
    return conninfo_to_dict(url).get("host") in (None, "", "localhost", "127.0.0.1", "::1")
