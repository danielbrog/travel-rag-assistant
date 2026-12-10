"""Helpers for the db tests. They never read DATABASE_URL or backend/.env, which may hold Neon."""

import os

from psycopg.conninfo import conninfo_to_dict, make_conninfo

DEFAULT_TEST_URL = "postgresql://travel@127.0.0.1:5432/travel"
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def server_url() -> str:
    """The server the db tests use: TEST_DATABASE_URL, else the local Docker database."""
    url = os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_URL)
    require_loopback(url)
    return url


def require_loopback(url: str) -> None:
    """Refuse any server but this machine, so DROP DATABASE can never reach Neon.

    libpq connects to hostaddr when given (ignoring host), and a service file can supply either,
    so both are checked and service is refused outright.
    """
    params = conninfo_to_dict(url)
    if "service" in params:
        raise RuntimeError("db tests don't accept a service= connection setting")
    checks = {"host": params.get("host")}  # required: no host means refuse, not guess
    if "hostaddr" in params:
        checks["hostaddr"] = params["hostaddr"]
    for key, value in checks.items():
        if value not in LOOPBACK_HOSTS:
            raise RuntimeError(f"db tests only run against a local database, not {key} {value!r}")


def with_dbname(url: str, dbname: str) -> str:
    """The same server and user, a different database."""
    return make_conninfo("", **{**conninfo_to_dict(url), "dbname": dbname})
