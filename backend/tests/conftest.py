import os
from collections.abc import Iterator

import psycopg
import pytest
from dbtest import server_url, with_dbname
from psycopg import sql

from travel_guide.db.connection import connect
from travel_guide.db.migrate import migrate

_DROP = sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)")


def live_enabled(environ) -> bool:
    """Live tests spend real money, so they run only when asked for by name."""
    return environ.get("RUN_LIVE_TESTS", "").strip() == "1"


def pytest_collection_modifyitems(config, items) -> None:
    # A marker filter can't do this: CI's own -m "not db" would replace one set in addopts.
    if live_enabled(os.environ):
        return
    skip = pytest.mark.skip(reason="calls the real Claude API: set RUN_LIVE_TESTS=1")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip)


def _admin_connection() -> psycopg.Connection:
    """Connect to the test server's own database, or skip (locally) when it isn't running."""
    try:
        return psycopg.connect(server_url(), autocommit=True, connect_timeout=3)
    except psycopg.OperationalError:
        if os.environ.get("CI"):
            raise  # in CI a missing database is a failure, not a skip
        pytest.skip("database not running: docker compose up -d --wait (from backend/)")


def _recreate(dbname: str) -> str:
    with _admin_connection() as admin:
        admin.execute(_DROP.format(sql.Identifier(dbname)))
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname)))
    return with_dbname(server_url(), dbname)


def _drop(dbname: str) -> None:
    with _admin_connection() as admin:
        admin.execute(_DROP.format(sql.Identifier(dbname)))


@pytest.fixture(scope="session")
def db_url() -> Iterator[str]:
    """A throwaway, migrated travel_test database for the whole run."""
    url = _recreate("travel_test")
    with connect(url, autocommit=True) as conn:
        migrate(conn)
    yield url
    _drop("travel_test")


@pytest.fixture
def conn(db_url: str) -> Iterator[psycopg.Connection]:
    """A connection to travel_test; everything a test writes is rolled back."""
    with connect(db_url) as connection:
        yield connection
        connection.rollback()


@pytest.fixture
def empty_db_url() -> Iterator[str]:
    """A fresh, unmigrated database for one test."""
    url = _recreate("travel_test_empty")
    yield url
    _drop("travel_test_empty")
