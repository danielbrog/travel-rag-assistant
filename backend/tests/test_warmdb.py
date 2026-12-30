"""POST /api/warmdb with a fake model, store and Claude: the access code, the cap, the sign-in."""

import json
import logging
import time
from contextlib import nullcontext
from datetime import date, timedelta
from types import SimpleNamespace

import psycopg
import pytest
from fastapi.testclient import TestClient

from travel_guide import answer as a
from travel_guide import aws, guards
from travel_guide.api import answer as answer_route
from travel_guide.api import before_app
from travel_guide.api import warm as route
from travel_guide.config import Settings, get_settings
from travel_guide.main import create_app

CODE = "maple-syrup"
DAY = date(2026, 12, 29)
PLANTED = "planted-message-sentinel"
SECRET = "neon-pooled-url-sentinel-0452"  # a stand-in; never a real URL shape (secret scan)
FEDERATED = {"anthropic_federation_rule_id": "fdrl_test", "anthropic_organization_id": "org-test"}


class FakeEmbedder:
    def __init__(self) -> None:
        self.calls = 0

    def embed(self, texts):
        self.calls += 1
        return [[0.0] * 384]


class FakeStore(answer_route.Store):
    """Counts connections and cap reads; never takes a place. `full` may be an exception."""

    def __init__(self, full: object = False) -> None:
        super().__init__(url="unused", cap=200)
        self.full = full
        self.connections = self.reads = 0

    def connection(self):
        self.connections += 1
        if isinstance(self.full, BaseException):
            raise self.full
        return nullcontext(None)

    def cap_state(self, conn):
        self.reads += 1
        return DAY, self.full

    def reserve(self, conn):
        raise AssertionError("warmdb must not take a cap place")


class FakeClaude:
    """Records Models list requests; refuses messages. `error` is raised by the list."""

    def __init__(self, error: BaseException | None = None) -> None:
        self.error = error
        self.listed: list[dict] = []
        self.models = SimpleNamespace(list=self._list)
        self.messages = SimpleNamespace(create=self._refuse)

    def _list(self, **kwargs):
        self.listed.append(kwargs)
        if self.error is not None:
            raise self.error

    def _refuse(self, **kwargs):
        raise AssertionError("warmdb must never send a message")


@pytest.fixture(autouse=True)
def embedder(monkeypatch):
    fake = FakeEmbedder()
    monkeypatch.setattr(route, "get_embedder", lambda: fake)
    return fake


def make_client(store=None, claude=None, memory=None, **settings):
    store = FakeStore() if store is None else store
    claude = FakeClaude() if claude is None else claude
    values = {"access_code": CODE, "anthropic_api_key": "test-key"} | settings
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, **values)
    if store is not False:
        app.dependency_overrides[answer_route.get_store] = lambda: store
    app.dependency_overrides[answer_route.get_claude] = lambda: claude
    if memory is not None:
        app.state.cap_memory = memory
    return TestClient(app), store, claude


def post(client, code=CODE, headers=None):
    sent = ({} if code is None else {"X-Access-Code": code.encode()}) | (headers or {})
    return client.post("/api/warmdb", headers=sent)


def lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.getMessage().startswith("warmdb")]


@pytest.mark.parametrize("code", [None, "wrong", "café"])
def test_a_wrong_or_missing_code_is_refused_before_any_work(embedder, code):
    client, store, claude = make_client()
    response = post(client, code)
    assert response.status_code == 401
    assert response.json()["code"] == "access_denied"
    assert (embedder.calls, store.connections, claude.listed) == (0, 0, [])


def test_a_wrong_code_reads_nothing_from_ssm(monkeypatch):
    read = []

    def parameter(name, region):
        read.append(name)
        return SECRET

    monkeypatch.setattr(aws, "read_parameter", parameter)
    client, _, _ = make_client(
        store=False, database_url_parameter="/travel-guide/database-url", aws_region="us-east-2"
    )
    assert post(client, "wrong").status_code == 401
    assert read == []


def test_without_an_access_code_set_it_is_not_configured():
    client, store, _ = make_client(access_code=None)
    response = post(client)
    assert response.status_code == 503
    assert response.json()["code"] == "not_configured"
    assert store.connections == 0


def test_with_an_api_key_it_warms_reads_the_cap_and_skips_the_sign_in(embedder, caplog):
    client, store, claude = make_client()
    with caplog.at_level(logging.INFO):
        response = post(client)
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert (embedder.calls, store.connections, store.reads, claude.listed) == (1, 1, 1, [])
    zone, load, embed, connect = lines(caplog)  # in this order, one line per step
    assert zone == "warmdb: zone=-"
    assert load.startswith("warmdb: load_ms=") and embed.startswith("warmdb: embed_ms=")
    assert connect.startswith("warmdb: connect_ms=") and connect.split("=")[1].isdigit()


def test_with_federation_it_signs_in_once_with_the_models_limits(caplog):
    client, store, claude = make_client(**FEDERATED)
    with caplog.at_level(logging.INFO):
        assert post(client).status_code == 200
    assert claude.listed == [{"limit": 1, "timeout": a.MODELS_TIMEOUT}]
    signin = lines(caplog)[-1]
    assert signin.startswith("warmdb: signin_ms=") and signin.split("=")[1].isdigit()


def test_late_it_skips_the_sign_in_and_still_answers_200(embedder, monkeypatch, caplog):
    # The setup counts towards the limit: a slow model load alone makes the sign-in too late.
    monkeypatch.setattr(route, "LATEST_SIGNIN_S", 0.05)
    slow = embedder.embed

    def embed(texts):
        time.sleep(0.1)
        return slow(texts)

    monkeypatch.setattr(embedder, "embed", embed)
    client, _, claude = make_client(**FEDERATED)
    with caplog.at_level(logging.INFO):
        assert post(client).status_code == 200
    assert claude.listed == []
    assert lines(caplog)[-1].startswith("warmdb: signin skipped elapsed_ms=")


def test_in_time_it_signs_in_under_the_same_limit(monkeypatch):
    monkeypatch.setattr(route, "LATEST_SIGNIN_S", 5.0)
    client, _, claude = make_client(**FEDERATED)
    assert post(client).status_code == 200
    assert len(claude.listed) == 1


def test_a_full_cap_is_429_remembered_and_skips_the_sign_in(caplog):
    # The memory's clock agrees with the fake database's day, whatever today's date is.
    memory = guards.CapMemory(today=lambda: DAY)
    client, store, claude = make_client(store=FakeStore(full=True), memory=memory, **FEDERATED)
    with caplog.at_level(logging.INFO):
        first, second = post(client), post(client)
    for response in (first, second):
        assert response.status_code == 429
        assert response.json()["code"] == "daily_limit"
    assert (store.connections, claude.listed) == (1, [])  # the second never connected
    assert "warmdb: daily_limit reached" in lines(caplog)
    assert "warmdb: daily_limit remembered" in lines(caplog)


def test_a_remembered_cap_is_429_without_the_database_until_the_date_moves(embedder):
    today = [DAY]
    memory = guards.CapMemory(today=lambda: today[0])
    memory.remember(DAY)
    client, store, _ = make_client(memory=memory)
    assert post(client).status_code == 429
    assert (embedder.calls, store.connections) == (0, 0)
    today[0] = DAY + timedelta(days=1)
    assert post(client).status_code == 200
    assert store.connections == 1


def test_a_database_failure_is_503_and_skips_the_sign_in(caplog):
    store = FakeStore(full=psycopg.OperationalError(PLANTED))
    client, _, claude = make_client(store=store, **FEDERATED)
    with caplog.at_level(logging.INFO):
        response = post(client)
    assert response.status_code == 503
    assert response.json()["code"] == "database_unavailable"
    assert claude.listed == []
    assert PLANTED not in caplog.text and PLANTED not in response.text


def test_an_unreadable_ssm_parameter_is_503_database_unavailable(monkeypatch):
    def unreadable(name, region):
        raise aws.ParameterUnavailable("SSM unavailable")

    monkeypatch.setattr(aws, "read_parameter", unreadable)
    client, _, claude = make_client(
        store=False, database_url_parameter="/travel-guide/database-url", aws_region="us-east-2"
    )
    response = post(client)
    assert response.status_code == 503
    assert response.json()["code"] == "database_unavailable"
    assert claude.listed == []


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (a.ClaudeUnavailable("Claude sign-in status 503"), 503, "upstream_unavailable"),
        (a.ClaudeFailed("Claude sign-in status 401"), 500, "server_error"),
    ],
)
def test_sign_in_errors_map_like_a_questions(error, status, code):
    client, store, _ = make_client(claude=FakeClaude(error), **FEDERATED)
    response = post(client)
    assert response.status_code == status
    assert response.json()["code"] == code
    assert store.connections == 1  # the wake still happened


def test_a_failed_warm_up_step_is_503_not_ready_logged_as_warmdb(embedder, monkeypatch, caplog):
    def fail(texts):
        raise RuntimeError(PLANTED)

    monkeypatch.setattr(embedder, "embed", fail)
    client, store, _ = make_client()
    with caplog.at_level(logging.INFO):
        response = post(client)
    assert response.status_code == 503
    assert response.json()["code"] == "not_ready"
    assert "warmdb failed at model: RuntimeError" in caplog.text
    assert store.connections == 0
    assert PLANTED not in caplog.text


def test_the_access_code_never_reaches_the_logs(caplog):
    client, _, _ = make_client(**FEDERATED)
    with caplog.at_level(logging.DEBUG, logger="travel_guide"):
        assert post(client).status_code == 200
        assert post(client, "wrong-code-sentinel").status_code == 401
    assert CODE not in caplog.text and "wrong-code-sentinel" not in caplog.text


def test_through_the_gateway_it_logs_the_time_before_the_app_as_warmdb(monkeypatch, caplog):
    now_ms = 1_767_000_000_000
    monkeypatch.setattr(before_app, "time", SimpleNamespace(time_ns=lambda: now_ms * 1_000_000))
    header = json.dumps({"timeEpoch": now_ms - 640})
    client, _, _ = make_client()
    with caplog.at_level(logging.INFO):
        assert post(client, headers={before_app.HEADER: header}).status_code == 200
    assert lines(caplog)[:2] == ["warmdb: before_app_ms=640", "warmdb: zone=-"]


def test_warmdb_is_post_only():
    client, _, _ = make_client()
    assert client.get("/api/warmdb", headers={"X-Access-Code": CODE}).status_code == 405
