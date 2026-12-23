"""POST /api/answer with a fake store and a fake Claude: guards, errors, refunds, privacy."""

import json
import logging
from contextlib import nullcontext
from datetime import UTC, date, datetime, timedelta, timezone
from types import SimpleNamespace

import psycopg
import pytest
from fakes import FakeClaude, connection_error, hit, overloaded, reply, status_error
from fastapi.testclient import TestClient

from travel_guide import answer as a
from travel_guide import aws, guards, main
from travel_guide.api import answer as route
from travel_guide.api import before_app
from travel_guide.config import Settings, get_settings
from travel_guide.main import create_app
from travel_guide.retrieve import RetrievalError

CODE = "maple-syrup"
SECRET_QUESTION = "Where can I find the hidden chowder shack in Halifax?"
DAY = date(2026, 12, 15)


class FakeStore(route.Store):
    """Counts connections, places taken and refunds; search returns `hits` or raises them.

    day=None: the cap is full, so reserve refuses on `refused_day` (the database's day).
    """

    def __init__(self, hits=None, day=DAY, refused_day=DAY) -> None:
        super().__init__(url="unused", cap=200)
        self.hits = [hit(1), hit(2, "Ontario")] if hits is None else hits
        self.day = day
        self.refused_day = refused_day
        self.connections = self.reserved = self.refunded = 0
        self.searches: list[tuple[str, int]] = []

    def connection(self):
        self.connections += 1
        return nullcontext(None)

    def reserve(self, conn):
        if isinstance(self.day, BaseException):
            raise self.day
        if self.day is None:
            return self.refused_day, False
        self.reserved += 1
        return self.day, True

    def search(self, conn, text, province, k):
        self.province = province
        self.searches.append((text, k))
        hits = self.hits(text) if callable(self.hits) else self.hits
        if isinstance(hits, BaseException):
            raise hits
        return hits

    def refund(self, day):
        assert day == self.day
        self.refunded += 1


@pytest.fixture(autouse=True)
def _no_real_claude(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("tests must not build a real Claude client")

    monkeypatch.setattr(a, "claude_client", refuse)
    monkeypatch.setattr(a, "federated_claude_client", refuse)


def make_client(store=None, claude=None, **settings) -> tuple[TestClient, FakeStore, FakeClaude]:
    store = store or FakeStore()
    claude = FakeClaude() if claude is None else claude
    values = {"access_code": CODE, "anthropic_api_key": "test-key"} | settings
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, **values)
    app.dependency_overrides[route.get_store] = lambda: store
    if claude is not False:
        app.dependency_overrides[route.get_claude] = lambda: claude
    return TestClient(app), store, claude


def ask(client, body=None, code=CODE):
    headers = {} if code is None else {"X-Access-Code": code}
    return client.post("/api/answer", json=body or {"question": SECRET_QUESTION}, headers=headers)


def test_answers_with_citations_built_from_hits():
    client, store, claude = make_client(claude=FakeClaude("Chowder [2], also [1] and [7]."))
    response = ask(client)
    assert response.status_code == 200
    body = response.json()
    assert body["answer"] == "Chowder [1], also [2] and."
    first = body["citations"][0]
    assert first["n"] == 1 and first["article"] == "Article 2"
    assert first["url"] == "https://en.wikivoyage.org/wiki/Article_2"
    assert first["quote"] == "Guide text number 2."
    assert body["provinces"] == ["Ontario", "Nova Scotia"]
    assert body["truncated"] is False
    assert (store.reserved, store.refunded, len(claude.calls)) == (1, 0, 1)


def test_history_and_province_reach_their_places():
    client, store, claude = make_client()
    body = {
        "question": "And in winter?",
        "history": [{"question": "Halifax food?", "answer": "Chowder [1]."}],
        "province": "nova scotia",
    }
    assert ask(client, body).status_code == 200
    assert store.province == "Nova Scotia"
    assert "<q>Halifax food?</q><a>Chowder .</a>" in claude.calls[0]["messages"][0]["content"]


@pytest.mark.parametrize("code", [None, "wrong", "café"])
def test_wrong_or_missing_code_is_refused_before_anything(code):
    client, store, claude = make_client()
    headers = {} if code is None else {"X-Access-Code": code.encode()}
    response = client.post("/api/answer", json={"question": "hi"}, headers=headers)
    assert response.status_code == 401
    assert response.json()["code"] == "access_denied"
    assert (store.reserved, len(claude.calls)) == (0, 0)


def test_wrong_code_beats_a_bad_body():
    client, _, _ = make_client()
    assert ask(client, {"question": ""}, code="wrong").status_code == 401


def test_unparseable_json_is_reported_before_the_code_but_costs_nothing():
    client, store, claude = make_client()
    headers = {"X-Access-Code": "wrong", "Content-Type": "application/json"}
    response = client.post("/api/answer", content=b"{not json", headers=headers)
    assert response.status_code == 422
    assert (store.reserved, len(claude.calls)) == (0, 0)


def test_province_with_no_matches_is_not_covered_without_claude():
    client, store, claude = make_client(store=FakeStore(hits=[]))
    response = ask(client, {"question": "Polar bears?", "province": "prince edward island"})
    assert response.status_code == 200
    assert "in Prince Edward Island" in response.json()["answer"]
    assert response.json()["citations"] == []
    assert (store.reserved, store.refunded, len(claude.calls)) == (1, 1, 0)


@pytest.mark.parametrize(
    "settings", [{"access_code": None}, {"access_code": "  "}, {"anthropic_api_key": None}]
)
def test_closed_until_both_secrets_are_set(settings):
    client, store, _ = make_client(claude=False, **settings)
    response = ask(client)
    assert (response.status_code, response.json()["code"]) == (503, "not_configured")
    assert store.reserved == 0


@pytest.mark.parametrize(
    "body",
    [
        {"question": "   "},
        {"question": "x" * 1001},
        {"question": "q", "history": [{"question": "q", "answer": "a"}] * 4},
        {"question": "q", "history": [{"question": "q", "answer": "a" * 8001}]},
        {"question": "q", "province": "Atlantis"},
        {"question": "q", "summary": "s" * 1001},
        {"question": "q", "suggested_question": "s" * 301},
        {"question": "q", "dropped": "unknown fields are refused"},
        {"question": "q", "history": [{"question": "q", "answer": "a", "extra": 1}]},
    ],
)
def test_bad_bodies_are_422_without_reserving(body):
    client, store, _ = make_client()
    response = ask(client, body)
    assert (response.status_code, response.json()["code"]) == (422, "invalid_request")
    assert store.reserved == 0


def test_422_never_echoes_the_question(caplog):
    client, _, _ = make_client()
    response = ask(client, {"question": SECRET_QUESTION * 30})
    assert response.status_code == 422
    assert "chowder" not in response.text
    assert "chowder" not in caplog.text


def test_daily_limit_is_429_and_calls_nothing():
    client, store, claude = make_client(store=FakeStore(day=None))
    response = ask(client)
    assert (response.status_code, response.json()["code"]) == (429, "daily_limit")
    assert (store.refunded, len(claude.calls)) == (0, 0)


class Clock:
    """The app's UTC date for cap memory, set by the test."""

    def __init__(self, day: date) -> None:
        self.day = day

    def __call__(self) -> date:
        return self.day


def capped_client(clock: Clock, **store):
    client, store, claude = make_client(store=FakeStore(day=None, **store))
    client.app.state.cap_memory = guards.CapMemory(today=clock)
    return client, store, claude


def test_a_remembered_daily_limit_is_the_same_429_without_the_database(caplog):
    caplog.set_level(logging.INFO, logger="travel_guide")
    client, store, claude = capped_client(Clock(DAY))
    first, second = ask(client), ask(client)
    assert first.status_code == second.status_code == 429
    assert first.json() == second.json()
    assert (store.connections, store.refunded, len(claude.calls)) == (1, 0, 0)
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("daily_limit")]
    assert lines == ["daily_limit: reached", "daily_limit: remembered"]
    assert "chowder" not in caplog.text.lower()


def test_cap_memory_keeps_the_access_code_and_body_checks_first():
    client, store, _ = capped_client(Clock(DAY))
    ask(client)
    assert ask(client, code="wrong").status_code == 401
    assert ask(client, {"question": ""}).status_code == 422
    assert store.connections == 1


def test_cap_memory_ends_when_the_utc_date_moves_on():
    clock = Clock(DAY)
    client, store, _ = capped_client(clock)
    ask(client)
    clock.day = date(2026, 12, 16)
    assert ask(client).status_code == 429
    assert store.connections == 2  # asked the database again


def test_cap_memory_keeps_the_databases_day_not_the_apps():
    # The database already says 16 December; this copy's clock still says the 15th.
    client, store, _ = capped_client(Clock(DAY), refused_day=date(2026, 12, 16))
    ask(client)
    ask(client)
    assert store.connections == 2


@pytest.mark.parametrize("day", [DAY, psycopg.OperationalError("db down")])
def test_an_answer_or_a_database_error_sets_no_cap_memory(day):
    client, store, _ = make_client(store=FakeStore(day=day))
    client.app.state.cap_memory = memory = guards.CapMemory(today=Clock(DAY))
    ask(client)
    ask(client)
    assert store.connections == 2 and not memory.is_reached()


def test_cap_memory_uses_the_utc_date(monkeypatch):
    # 02:00 UTC on the 16th is still the 15th in Toronto, so a wrong clock fails here.
    instant = datetime(2026, 12, 16, 2, 0, tzinfo=UTC)

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):  # no zone: Toronto's time, so local time fails on any machine
            return instant.astimezone(tz or timezone(timedelta(hours=-5)))

    monkeypatch.setattr(guards, "datetime", FixedDatetime)
    memory = guards.CapMemory()
    memory.remember(date(2026, 12, 16))
    assert memory.is_reached()
    memory.remember(date(2026, 12, 15))
    assert not memory.is_reached()


@pytest.mark.parametrize(
    ("store", "claude", "status", "code"),
    [
        (dict(day=psycopg.OperationalError("db down")), None, 503, "database_unavailable"),
        (dict(hits=RetrievalError("not loaded")), None, 503, "not_ready"),
        (dict(hits=[]), None, 503, "not_ready"),
        (dict(hits=[hit(1, source_url="https://bad.example/x")]), None, 503, "not_ready"),
        ({}, status_error(400), 503, "upstream_unavailable"),
        ({}, status_error(429), 503, "upstream_unavailable"),
        ({}, status_error(401), 500, "server_error"),
        (dict(hits=KeyError(SECRET_QUESTION)), None, 500, "server_error"),
    ],
)
def test_failures_before_claude_answers_refund_once(store, claude, status, code, caplog):
    # Built here, not in the list above, so no counter carries over between runs.
    client, store, _ = make_client(store=FakeStore(**store), claude=claude and FakeClaude(claude))
    with caplog.at_level(logging.INFO):
        response = ask(client)
    assert (response.status_code, response.json()["code"]) == (status, code)
    assert store.refunded == (1 if store.reserved else 0)
    assert "chowder" not in response.text.lower()
    assert "chowder" not in caplog.text.lower()


def test_no_refund_once_claude_has_answered():
    client, store, _ = make_client(claude=FakeClaude("   "))
    response = ask(client)
    assert (response.status_code, response.json()["code"]) == (500, "server_error")
    assert (store.reserved, store.refunded) == (1, 0)


def test_truncated_answer_is_flagged():
    client, _, _ = make_client(claude=FakeClaude(reply("Cut off [1]", stop_reason="max_tokens")))
    assert ask(client).json()["truncated"] is True


def test_success_logs_numbers_only(caplog):
    client, _, _ = make_client()
    with caplog.at_level(logging.INFO):
        ask(client)
    assert "answer: in=3000 out=200" in caplog.text
    assert "chowder" not in caplog.text.lower()


@pytest.mark.parametrize(
    ("method", "path", "status", "code"),
    [("get", "/api/answer", 405, "method_not_allowed"), ("get", "/api/nope", 404, "not_found")],
)
def test_other_errors_use_the_same_body(method, path, status, code):
    client, _, _ = make_client()
    response = getattr(client, method)(path)
    assert response.status_code == status
    assert response.json()["code"] == code


def test_405_keeps_its_allow_header():
    client, _, _ = make_client()
    assert client.get("/api/answer").headers["allow"] == "POST"


SUMMARY = "The visitor is planning Toronto: food, museums."
SUGGESTED = "What are the best restaurants in Toronto?"


def tagged(text, summary=None, suggest=None, stop_reason="end_turn"):
    parts = [text]
    if summary is not None:
        parts.append(f"<summary_update>{summary}</summary_update>")
    if suggest is not None:
        parts.append(f"<suggest>{suggest}</suggest>")
    return reply("\n".join(parts), stop_reason)


def test_first_question_is_one_search_of_8_and_returns_an_empty_summary():
    client, store, _ = make_client()
    body = ask(client, {"question": "Toronto?"}).json()
    assert store.searches == [("Toronto?", 8)]
    assert (body["summary"], body["suggested_question"]) == ("", None)


def test_follow_up_searches_alone_then_with_each_earlier_question():
    client, store, _ = make_client()
    history = [{"question": q, "answer": "a"} for q in ("Toronto?", "Banff?", "Ottawa?")]
    ask(client, {"question": "Restaurants?", "history": history, "province": "ontario"})
    assert store.searches == [
        ("Restaurants?", 12),
        ("Ottawa? Restaurants?", 12),
        ("Banff? Restaurants?", 12),
        ("Toronto? Restaurants?", 12),
    ]
    assert store.province == "Ontario"


def test_follow_up_merges_equal_shares_into_12_chunks():
    lists = {"Q": [hit(n) for n in range(1, 13)], "A? Q": [hit(n) for n in range(101, 113)]}
    client, store, claude = make_client(store=FakeStore(hits=lambda text: lists[text]))
    ask(client, {"question": "Q", "history": [{"question": "A?", "answer": "a"}]})
    sent = claude.calls[0]["messages"][0]["content"]
    assert sent.count("<source id=") == 12
    assert "Article 106" in sent and "Article 6" in sent and "Article 7" not in sent


def test_suggestion_adds_a_search_and_reaches_claude():
    client, store, claude = make_client()
    ask(client, {"question": "yes", "suggested_question": SUGGESTED})
    assert store.searches == [("yes", 12), (f"{SUGGESTED} yes", 12)]
    content = claude.calls[0]["messages"][0]["content"]
    assert f"<suggested_question>{SUGGESTED}</suggested_question>" in content


def test_non_wikivoyage_chunks_are_skipped_before_the_merge():
    hits = [hit(1, source_url="https://bad.example/x")] + [hit(n) for n in range(2, 14)]
    client, _, claude = make_client(store=FakeStore(hits=hits))
    ask(client, {"question": "Q", "history": [{"question": "A?", "answer": "a"}]})
    sent = claude.calls[0]["messages"][0]["content"]
    assert sent.count("<source id=") == 12 and "bad.example" not in sent


def test_new_summary_and_suggestion_come_back_and_leave_the_answer():
    claude = FakeClaude(tagged("Try Kensington Market [1].", SUMMARY, SUGGESTED))
    client, _, claude = make_client(claude=claude)
    body = ask(client, {"question": "Food?", "summary": "Old note."}).json()
    assert body["answer"] == "Try Kensington Market [1]."
    assert (body["summary"], body["suggested_question"]) == (SUMMARY, SUGGESTED)
    assert "<summary>Old note.</summary>" in claude.calls[0]["messages"][0]["content"]


@pytest.mark.parametrize(
    "reply_",
    [
        tagged("Answer [1]."),
        tagged("Answer [1].", summary="   "),
        reply("Answer [1].\n<summary_update>The visitor wa", "max_tokens"),
    ],
)
def test_missing_empty_or_cut_summary_keeps_the_one_sent(reply_):
    client, _, _ = make_client(claude=FakeClaude(reply_))
    body = ask(client, {"question": "Food?", "summary": SUMMARY}).json()
    assert (body["summary"], body["answer"], body["truncated"]) == (SUMMARY, "Answer [1].", False)


def test_province_with_no_matches_keeps_the_summary():
    client, _, _ = make_client(store=FakeStore(hits=[]))
    body = ask(client, {"question": "Q", "province": "yukon", "summary": SUMMARY}).json()
    assert (body["summary"], body["suggested_question"]) == (SUMMARY, None)


def test_follow_up_chips_only_from_two_cited_provinces():
    hits = [hit(1, "Ontario"), hit(2, "Alberta"), hit(3, "Quebec")]
    history = [{"question": "Banff?", "answer": "a"}]
    client, _, _ = make_client(store=FakeStore(hits=hits), claude=FakeClaude("Skiing [2]."))
    assert ask(client, {"question": "Winter?", "history": history}).json()["provinces"] == []
    client, _, _ = make_client(store=FakeStore(hits=hits), claude=FakeClaude("A [1]. B [2]."))
    body = ask(client, {"question": "Winter?", "history": history}).json()
    assert body["provinces"] == ["Ontario", "Alberta"]


def test_summary_and_suggestion_never_reach_logs_or_error_bodies(caplog):
    secret_summary, secret_suggestion = "Secret plan: SUMMARYTEXT", "Secret SUGGESTTEXT?"
    claude = FakeClaude(tagged("Answer [1].", secret_summary, secret_suggestion))
    client, _, _ = make_client(claude=claude)
    with caplog.at_level(logging.DEBUG):
        ok = ask(client, {"question": SECRET_QUESTION, "summary": "SENTSUMMARY"})
        bad = ask(client, {"question": "q", "summary": "SENTSUMMARY" * 100})
    assert ok.status_code == 200 and bad.status_code == 422
    for text in ("SUMMARYTEXT", "SUGGESTTEXT", "SENTSUMMARY", SECRET_QUESTION):
        assert text not in caplog.text
    assert "SENTSUMMARY" not in bad.text


FED_IDS = {"anthropic_federation_rule_id": "fdrl_1", "anthropic_organization_id": "org"}


def settings_with(**values) -> Settings:
    return Settings(_env_file=None, **values)


def test_get_claude_prefers_federation_over_a_key(monkeypatch):
    monkeypatch.setattr(a, "federated_claude_client", lambda fed, region: ("fed", fed, region))
    monkeypatch.setattr(a, "claude_client", lambda key: ("key", key))
    both = settings_with(anthropic_api_key="k", aws_region="us-east-2", **FED_IDS)
    assert route.get_claude(both)[0] == "fed"
    assert route.get_claude(both)[2] == "us-east-2"
    assert route.get_claude(settings_with(anthropic_api_key="k")) == ("key", "k")


def test_get_claude_with_neither_is_not_configured():
    with pytest.raises(route.ApiError) as raised:
        route.get_claude(settings_with(anthropic_federation_rule_id="fdrl_1"))
    assert raised.value.code == "not_configured"


def test_store_reads_the_url_from_ssm_only_when_a_parameter_is_named(monkeypatch):
    reads = []
    monkeypatch.setattr(aws, "read_parameter", lambda name, region: reads.append(name) or "pooled")
    assert route.get_store(settings_with(database_url="local")).url == "local"
    named = settings_with(
        database_url="local", database_url_parameter="/travel/db", aws_region="us-east-2"
    )
    assert route.get_store(named).url == "pooled"
    assert reads == ["/travel/db"]


def test_unreadable_ssm_setting_is_503_without_reserving(monkeypatch):
    def fail(name, region):
        raise aws.ParameterUnavailable("Could not read a setting")

    monkeypatch.setattr(aws, "read_parameter", fail)
    values = {
        "access_code": CODE,
        "anthropic_api_key": "k",
        "database_url_parameter": "/travel/db",
        "aws_region": "us-east-2",
    }
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, **values)
    app.dependency_overrides[route.get_claude] = lambda: FakeClaude()
    response = ask(TestClient(app))
    assert (response.status_code, response.json()["code"]) == (503, "database_unavailable")


def test_out_of_time_before_claude_is_a_refunded_503(monkeypatch):
    monkeypatch.setattr(a, "claude_timeout", lambda elapsed, federated: None)
    client, store, claude = make_client()
    response = ask(client)
    assert (response.status_code, response.json()["code"]) == (503, "upstream_unavailable")
    assert (store.refunded, len(claude.calls)) == (1, 0)


def test_claude_gets_the_time_left_as_its_timeout(monkeypatch):
    monkeypatch.setattr(a, "claude_timeout", lambda elapsed, federated: 7.5)
    client, _, claude = make_client()
    assert ask(client).status_code == 200
    assert claude.calls[0]["timeout"] == 7.5


@pytest.mark.parametrize(
    "values",
    [
        {"anthropic_api_key": "k", "database_url_parameter": "/travel/db"},  # SSM, no region
        FED_IDS,  # federation, no region
    ],
)
def test_aws_settings_without_a_region_are_not_configured(values):
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: settings_with(access_code=CODE, **values)
    response = ask(TestClient(app))
    assert (response.status_code, response.json()["code"]) == (503, "not_configured")


@pytest.mark.parametrize(("extra", "federated"), [(FED_IDS, True), ({}, False)])
def test_the_budget_is_told_whether_sign_in_needs_time(monkeypatch, extra, federated):
    seen = []
    monkeypatch.setattr(a, "claude_timeout", lambda elapsed, fed: seen.append(fed) or 10.0)
    client, _, _ = make_client(aws_region="us-east-2", **extra)
    assert ask(client).status_code == 200
    assert seen == [federated]


def test_the_clock_starts_when_the_request_reaches_the_app(monkeypatch):
    # The middleware reads 100 s; the route reads 107 s, as if the SSM read and the search had
    # taken 7 s before the budget check.
    monkeypatch.setattr(main, "time", SimpleNamespace(perf_counter=lambda: 100.0))
    monkeypatch.setattr(route, "time", SimpleNamespace(perf_counter=lambda: 107.0))
    elapsed = []
    monkeypatch.setattr(a, "claude_timeout", lambda s, fed: elapsed.append(s) or 10.0)
    client, _, _ = make_client()
    assert ask(client).status_code == 200
    assert elapsed == [7.0]


ROLE_AND_HOST = "app-role-x9 at ep-example-pooler.invalid"  # made up; must never reach logs


class FakeSsm:
    """Counts SSM reads; the value is a stand-in, never a real URL shape (secret scan)."""

    def __init__(self) -> None:
        self.reads = 0

    def get_parameter(self, **kwargs):
        self.reads += 1
        return {"Parameter": {"Value": "pooled-url-sentinel"}}


@pytest.fixture
def ssm_app(monkeypatch):
    """The real get_store and Store, reading the URL through a fake SSM client; connect fails
    with `connect_error`."""
    aws.read_parameter.cache_clear()
    ssm = FakeSsm()
    monkeypatch.setattr(aws, "_client", lambda service, region: ssm)
    errors = []

    def fail(url, **kwargs):
        assert url == "pooled-url-sentinel"
        raise errors[0]

    monkeypatch.setattr(route, "connect", fail)
    values = {
        "access_code": CODE,
        "anthropic_api_key": "k",
        "database_url_parameter": "/travel/db",
        "aws_region": "us-east-2",
    }
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, **values)
    app.dependency_overrides[route.get_claude] = lambda: FakeClaude()
    yield TestClient(app), ssm, errors
    aws.read_parameter.cache_clear()


@pytest.mark.parametrize(
    "message",
    [
        # Neon's proxy (checked against the pooled host) and Postgres's own quoting.
        f"ERROR: password authentication failed for user 'app-role-x9' ({ROLE_AND_HOST})",
        f'FATAL:  password authentication failed for user "app-role-x9" ({ROLE_AND_HOST})',
    ],
)
def test_a_refused_password_reads_the_url_again_next_question(ssm_app, message, caplog):
    client, ssm, errors = ssm_app
    errors.append(psycopg.OperationalError(message))
    with caplog.at_level(logging.INFO):
        first, second = ask(client), ask(client)
    for response in (first, second):
        assert (response.status_code, response.json()["code"]) == (503, "database_unavailable")
    assert ssm.reads == 2  # forgotten after the first refusal
    assert "database password refused" in caplog.text
    assert "app-role-x9" not in caplog.text and "pooler" not in caplog.text
    assert "chowder" not in caplog.text.lower()


def test_other_connection_failures_keep_the_url(ssm_app):
    client, ssm, errors = ssm_app
    errors.append(psycopg.OperationalError(f"connection timeout expired ({ROLE_AND_HOST})"))
    ask(client)
    ask(client)
    assert ssm.reads == 1


def test_timings_are_logged_on_an_answer(caplog):
    client, _, _ = make_client()
    with caplog.at_level(logging.INFO):
        assert ask(client).status_code == 200
    assert "timings: setup_ms=" in caplog.text and "connect_ms=" in caplog.text
    assert "timings: reserve_ms=" in caplog.text and "timings: retrieve_ms=" in caplog.text


def test_steps_before_a_failed_search_are_still_logged(caplog):
    client, _, _ = make_client(store=FakeStore(hits=RetrievalError("not loaded")))
    with caplog.at_level(logging.INFO):
        assert ask(client).status_code == 503
    assert "connect_ms=" in caplog.text and "reserve_ms=" in caplog.text
    assert "retrieve_ms=" not in caplog.text


def test_the_connect_is_logged_before_the_cap_is_checked(caplog):
    client, _, _ = make_client(store=FakeStore(day=psycopg.OperationalError("db down")))
    with caplog.at_level(logging.INFO):
        assert ask(client).status_code == 503
    assert "connect_ms=" in caplog.text and "reserve_ms=" not in caplog.text


def test_timings_are_logged_even_when_out_of_time(monkeypatch, caplog):
    monkeypatch.setattr(a, "claude_timeout", lambda elapsed, federated: None)
    client, _, _ = make_client()
    with caplog.at_level(logging.INFO):
        assert ask(client).status_code == 503
    assert "timings: setup_ms=" in caplog.text
    assert "timings: retrieve_ms=" in caplog.text  # logged before the budget check


# The time-related log lines (slice 12d): out of time, Claude's timeout, the cause, before_app.
def test_out_of_time_logs_its_own_line_without_a_timeout_or_cause(monkeypatch, caplog):
    monkeypatch.setattr(main, "time", SimpleNamespace(perf_counter=lambda: 100.0))
    monkeypatch.setattr(route, "time", SimpleNamespace(perf_counter=lambda: 107.0))
    monkeypatch.setattr(a, "claude_timeout", lambda elapsed, federated: None)
    client, store, claude = make_client()
    with caplog.at_level(logging.INFO):
        response = ask(client)
    assert (response.status_code, store.refunded, len(claude.calls)) == (503, 1, 0)
    assert "out of time: elapsed_ms=7000" in caplog.messages
    assert "/api/answer upstream_unavailable: ClaudeUnavailable" in caplog.messages
    assert not [m for m in caplog.messages if "claude_timeout_ms" in m or " from " in m]


def test_a_cut_off_claude_logs_its_timeout_and_the_cause(monkeypatch, caplog):
    monkeypatch.setattr(a, "claude_timeout", lambda elapsed, federated: 7.5)
    client, store, _ = make_client(claude=FakeClaude(connection_error()))
    with caplog.at_level(logging.INFO):
        assert ask(client).status_code == 503
    assert store.refunded == 1
    assert "timings: claude_timeout_ms=7500" in caplog.messages
    assert "/api/answer upstream_unavailable: ClaudeUnavailable from APITimeoutError" in (
        caplog.messages
    )
    assert not [m for m in caplog.messages if m.startswith("out of time")]


def test_a_claude_outage_logs_its_status_cause_not_out_of_time(caplog):
    client, _, _ = make_client(claude=FakeClaude(overloaded()))
    with caplog.at_level(logging.INFO):
        assert ask(client).status_code == 503
    assert "/api/answer upstream_unavailable: ClaudeUnavailable from OverloadedError" in (
        caplog.messages
    )
    assert not [m for m in caplog.messages if m.startswith("out of time")]


NOW_MS = 1_766_448_000_000  # a fixed "now" for before_app's wall clock
PRIVATE = {  # stand-ins for what the request context holds; none may reach the logs
    "accountId": "account-sentinel",
    "domainName": "domain-sentinel.invalid",
    "requestId": "request-sentinel",
    "http": {"sourceIp": "203.0.113.77", "userAgent": "agent-sentinel"},
}


@pytest.fixture
def frozen(monkeypatch):
    monkeypatch.setattr(before_app, "time", SimpleNamespace(time_ns=lambda: NOW_MS * 1_000_000))


def context(time_epoch) -> str:
    return json.dumps({**PRIVATE, "timeEpoch": time_epoch})


def ask_with(header: str | None, code=CODE, path="/api/answer"):
    client, _, _ = make_client()
    headers = {} if code is None else {"X-Access-Code": code}
    if header is not None:
        headers[before_app.HEADER] = header
    return client.post(path, json={"question": SECRET_QUESTION}, headers=headers)


def before_app_lines(caplog) -> list[str]:
    return [m for m in caplog.messages if "before_app_ms" in m]


def test_before_app_logs_only_the_gap_and_nothing_else_from_the_header(frozen, caplog):
    with caplog.at_level(logging.INFO):
        assert ask_with(context(NOW_MS - 5432)).status_code == 200
    assert before_app_lines(caplog) == ["timings: before_app_ms=5432"]
    for value in ("account-sentinel", "domain-sentinel", "request-sentinel", "203.0.113.77"):
        assert value not in caplog.text
    assert "agent-sentinel" not in caplog.text


@pytest.mark.parametrize(
    ("gap", "shown"),
    [
        (-5000, "-5000"),
        (-1, "-1"),
        (0, "0"),
        (30001, "30001"),
        (900000, "900000"),
        (-5001, "-"),
        (900001, "-"),
    ],
)
def test_before_app_window(frozen, caplog, gap, shown):
    with caplog.at_level(logging.INFO):
        ask_with(context(NOW_MS - gap))
    assert before_app_lines(caplog) == [f"timings: before_app_ms={shown}"]


@pytest.mark.parametrize(
    "header",
    [
        "x",
        "[1, 2]",
        '"text"',
        "{}",
        context(str(NOW_MS)),
        context(True),
        context(float(NOW_MS)),
        context(None),
        '{"timeEpoch": ' + "9" * 5000 + "}",
        "[" * 100_000 + "]" * 100_000,
    ],
    ids=[
        "not-json",
        "list",
        "string",
        "empty",
        "str",
        "bool",
        "float",
        "null-field",
        "huge",
        "deep",
    ],
)
def test_a_header_without_a_usable_time_logs_a_dash_and_none_of_its_text(frozen, caplog, header):
    with caplog.at_level(logging.INFO):
        response = ask_with(header)
    assert response.status_code == 200
    assert before_app_lines(caplog) == ["timings: before_app_ms=-"]
    assert "sentinel" not in caplog.text and "9999999999" not in caplog.text


@pytest.mark.parametrize("header", [None, "null"])
def test_no_header_or_a_null_one_logs_nothing(frozen, caplog, header):
    with caplog.at_level(logging.INFO):
        assert ask_with(header).status_code == 200
    assert before_app_lines(caplog) == []


def test_health_with_the_header_logs_nothing(frozen, caplog):
    client, _, _ = make_client()
    with caplog.at_level(logging.INFO):
        client.get("/api/health", headers={before_app.HEADER: context(NOW_MS)})
    assert before_app_lines(caplog) == []


def test_a_wrong_code_still_logs_the_gap(frozen, caplog):
    with caplog.at_level(logging.INFO):
        assert ask_with(context(NOW_MS - 40), code="wrong").status_code == 401
    assert before_app_lines(caplog) == ["timings: before_app_ms=40"]


def test_before_app_never_fails_a_request(monkeypatch, caplog):
    def broken():
        raise RuntimeError("clock-sentinel")

    monkeypatch.setattr(before_app, "time", SimpleNamespace(time_ns=broken))
    with caplog.at_level(logging.INFO):
        assert ask_with(context(NOW_MS)).status_code == 200
    assert "clock-sentinel" not in caplog.text


def test_a_failing_log_call_never_fails_a_request(frozen, monkeypatch):
    def broken(*args):
        raise RuntimeError("log-sentinel")

    monkeypatch.setattr(before_app, "logger", SimpleNamespace(info=broken))
    assert ask_with(context(NOW_MS)).status_code == 200


def test_a_get_on_the_answer_path_logs_nothing(frozen, caplog):
    client, _, _ = make_client()
    with caplog.at_level(logging.INFO):
        client.get("/api/answer", headers={before_app.HEADER: context(NOW_MS)})
    assert before_app_lines(caplog) == []
