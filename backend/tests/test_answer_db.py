"""The daily cap and the answer route's store against travel_test (committed, then cleaned up)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pytest
from fakes import FakeClaude
from fastapi.testclient import TestClient
from test_retrieve_db import QUERY, add_article, add_chunk, add_recipe, vec

from travel_guide import guards
from travel_guide.api import answer as route
from travel_guide.config import Settings, get_settings
from travel_guide.db.connection import connect
from travel_guide.main import create_app
from travel_guide.retrieve import retrieve

pytestmark = pytest.mark.db


@pytest.fixture
def db(db_url):
    """An autocommit connection; every table this file writes is emptied afterwards."""
    with connect(db_url, autocommit=True) as conn:
        yield conn
        conn.execute("TRUNCATE daily_usage, chunks, articles, ingest_recipes CASCADE")


def count(conn, day=None) -> int | None:
    today = "(now() AT TIME ZONE 'UTC')::date"
    sql = f"SELECT questions FROM daily_usage WHERE day = coalesce(%s, {today})"
    row = conn.execute(sql, (day,)).fetchone()
    return row and row[0]


def utc_today(conn) -> date:
    return conn.execute("SELECT (now() AT TIME ZONE 'UTC')::date").fetchone()[0]


def test_reserve_counts_until_the_cap_and_names_the_day_it_refused_on(db):
    results = [guards.reserve(db, 2) for _ in range(3)]
    assert [taken for _, taken in results] == [True, True, False]
    assert len({day for day, _ in results}) == 1  # the refusal's day is the counted day
    assert results[0][0] == utc_today(db)
    assert count(db) == 2


def test_cap_of_zero_refuses_everything_on_today(db):
    assert guards.reserve(db, 0) == (utc_today(db), False)
    assert count(db) is None


def test_cap_state_with_no_row_today_is_not_full_and_writes_nothing(db):
    assert guards.cap_state(db, 2) == (utc_today(db), False)
    assert count(db) is None


def test_cap_state_is_full_at_the_cap_and_agrees_with_reserve(db):
    guards.reserve(db, 2)
    assert guards.cap_state(db, 2) == (utc_today(db), False)  # one below the cap
    guards.reserve(db, 2)
    assert guards.cap_state(db, 2) == (utc_today(db), True)  # at the cap
    assert guards.reserve(db, 2)[1] is False  # reserve agrees
    assert count(db) == 2


def test_cap_state_with_a_cap_of_zero_is_full(db):
    assert guards.cap_state(db, 0) == (utc_today(db), True)
    assert count(db) is None


def test_cap_state_ignores_other_days(db):
    db.execute(
        "INSERT INTO daily_usage (day, questions) VALUES (%s, 5)",
        (utc_today(db) - timedelta(days=1),),
    )
    assert guards.cap_state(db, 2) == (utc_today(db), False)


def test_concurrent_reserves_never_pass_the_cap(db_url, db):
    def one(_):
        with connect(db_url, autocommit=True) as conn:
            return guards.reserve(conn, 5)

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(one, range(20)))
    assert sum(taken for _, taken in results) == 5
    assert count(db) == 5


def test_refund_hits_the_counted_day_only_and_never_goes_below_zero(db):
    day, _ = guards.reserve(db, 10)
    guards.refund(db, day - timedelta(days=1))  # e.g. a refund just after midnight
    assert count(db) == 1
    guards.refund(db, day)
    guards.refund(db, day)
    assert count(db) == 0


def test_store_closes_its_connection_before_claude_and_counts_the_question(db_url, db):
    recipe = add_recipe(db)
    halifax = add_article(db, "Halifax", ["Canada", "Nova Scotia", "Halifax"], "Nova Scotia")
    add_chunk(db, recipe, halifax, "halifax", vec(1.0, 0.0))

    class TestStore(route.Store):
        def connection(self):
            self.conn = super().connection()
            return self.conn

        def search(self, conn, text, province, k):  # the fixed test embedder, not MiniLM
            return retrieve(conn, text, k=k, province=province, embedder=QUERY)

    store = TestStore(db_url, cap=10)

    class CheckingClaude(FakeClaude):
        def create(self, **kwargs):
            assert store.conn.closed, "the database connection must close before Claude is called"
            return super().create(**kwargs)

    app = create_app()
    settings = Settings(_env_file=None, access_code="code", anthropic_api_key="key")
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[route.get_store] = lambda: store
    app.dependency_overrides[route.get_claude] = lambda: CheckingClaude("Chowder [1].")
    response = TestClient(app).post(
        "/api/answer", json={"question": "chowder?"}, headers={"X-Access-Code": "code"}
    )
    assert response.status_code == 200
    assert response.json()["citations"][0]["article"] == "Halifax"
    assert count(db) == 1


def test_warmdb_reads_the_cap_without_counting_and_refuses_once_it_is_full(db_url, db, monkeypatch):
    model = type("Model", (), {"embed": lambda self, texts: [[0.0] * 384]})()
    monkeypatch.setattr("travel_guide.api.warm.get_embedder", lambda: model)
    app = create_app()
    settings = Settings(_env_file=None, access_code="code", anthropic_api_key="key")
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[route.get_store] = lambda: route.Store(db_url, cap=1)
    client = TestClient(app)

    def warmdb():
        return client.post("/api/warmdb", headers={"X-Access-Code": "code"}).status_code

    assert warmdb() == 200
    assert count(db) is None  # read, never counted
    guards.reserve(db, 1)
    assert warmdb() == 429
    assert count(db) == 1
    assert app.state.cap_memory.is_reached()


def test_store_refund_survives_a_dead_database():
    route.Store("postgresql://nobody@127.0.0.1:1/none", cap=1).refund(date(2026, 12, 15))
