"""POST /api/warm with a fake embedder and stubbed AWS clients: no model, no AWS, no Claude."""

import json
import logging
from types import SimpleNamespace

import anthropic.resources.messages
import pytest
from fastapi.testclient import TestClient

from travel_guide import answer as a
from travel_guide import aws
from travel_guide.api import before_app
from travel_guide.api import warm as route
from travel_guide.config import Settings, get_settings
from travel_guide.main import create_app

SECRET = "neon-pooled-url-sentinel-0452"  # a stand-in; never a real URL shape (secret scan)
PLANTED = "planted-message-sentinel"
DEPLOYED = {
    "database_url_parameter": "/travel-guide/database-url",
    "aws_region": "us-east-2",
    "anthropic_federation_rule_id": "fdrl_test",
    "anthropic_organization_id": "org-test",
}


class FakeEmbedder:
    def __init__(self) -> None:
        self.texts: list[list[str]] = []

    def embed(self, texts):
        self.texts.append(list(texts))
        return [[0.0] * 384]


class FakeSsm:
    def __init__(self) -> None:
        self.calls = 0

    def get_parameter(self, **kwargs):
        self.calls += 1
        return {"Parameter": {"Value": SECRET}}


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    """A fake model, stubbed AWS clients, and failures for anything that would sign in or ask."""
    embedder, ssm, built = FakeEmbedder(), FakeSsm(), []

    def client(service, region):
        built.append(service)
        return ssm if service == "ssm" else object()

    def refuse(*args, **kwargs):
        raise AssertionError("warm must not sign in or call Claude")

    monkeypatch.setattr(route, "get_embedder", lambda: embedder)
    monkeypatch.setattr(aws, "_client", client)
    monkeypatch.setattr(aws, "identity_token", refuse)
    monkeypatch.setattr(anthropic.resources.messages.Messages, "create", refuse)
    # Taken now: a test may patch one of these, and its patch is still in place at teardown.
    caches = (aws.read_parameter, aws.zone_id, a.federated_claude_client, a.claude_client)
    for cached in caches:
        cached.cache_clear()
    yield embedder, ssm, built
    for cached in caches:
        cached.cache_clear()


def make_client(**settings) -> TestClient:
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(_env_file=None, **settings)
    return TestClient(app)


def warm_lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.getMessage().startswith("warm")]


def test_local_warm_loads_and_embeds_once_and_touches_no_aws(fakes, caplog):
    embedder, ssm, built = fakes
    with caplog.at_level(logging.INFO):
        response = make_client().post("/api/warm")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert embedder.texts == [[route.WARM_TEXT]]
    assert built == [] and ssm.calls == 0
    zone, load, embed = warm_lines(caplog)  # in this order, one line per step
    assert zone == "warm: zone=-"
    assert load.startswith("warm: load_ms=") and load.split("=")[1].isdigit()
    assert embed.startswith("warm: embed_ms=") and embed.split("=")[1].isdigit()


def test_deployed_warm_reads_ssm_once_and_builds_clients_without_signing_in(fakes, caplog):
    embedder, ssm, built = fakes
    client = make_client(**DEPLOYED)
    with caplog.at_level(logging.INFO):
        assert client.post("/api/warm").status_code == 200
        assert client.post("/api/warm").status_code == 200
    assert ssm.calls == 1  # kept for the next question
    assert "sts" in built
    assert a.federated_claude_client.cache_info().currsize == 1  # the question's client, ready
    assert len(embedder.texts) == 2
    assert SECRET not in caplog.text


def test_deployed_warm_with_an_api_key_skips_sts(fakes):
    _, ssm, built = fakes
    settings = {k: v for k, v in DEPLOYED.items() if "federation" not in k and "organ" not in k}
    response = make_client(**settings, anthropic_api_key="test-key").post("/api/warm")
    assert response.status_code == 200
    assert ssm.calls == 1 and "sts" not in built


def test_warm_never_connects_to_the_database(fakes, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("warm must not connect to Neon")

    monkeypatch.setattr("travel_guide.api.answer.connect", refuse)
    monkeypatch.setattr("travel_guide.db.connection.connect", refuse)
    assert make_client(**DEPLOYED).post("/api/warm").status_code == 200


def test_warm_needs_no_access_code_even_when_one_is_set():
    assert make_client().post("/api/warm").status_code == 200  # no ACCESS_CODE at all
    client = make_client(access_code="maple-syrup")
    assert client.post("/api/warm").status_code == 200
    assert client.post("/api/warm", headers={"X-Access-Code": "wrong"}).status_code == 200


@pytest.mark.parametrize(
    "body",
    [None, b'{"source": "keep-warm"}', b"not json at all", b'{"question": "x"}'],
)
def test_warm_ignores_any_body(body):
    response = make_client().post("/api/warm", content=body)
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_warm_is_post_only():
    client = make_client()
    assert client.get("/api/warm").status_code == 405
    assert client.post("/warm").status_code == 404


def test_warm_logs_the_zone_from_the_metadata_endpoint(monkeypatch, caplog):
    asked = []

    def zone(api, token):
        asked.append((api, token))
        return "use2-az1"

    monkeypatch.setattr(aws, "zone_id", zone)
    client = make_client(
        aws_lambda_metadata_api="169.254.100.1:9001", aws_lambda_metadata_token="t"
    )
    with caplog.at_level(logging.INFO):
        assert client.post("/api/warm").status_code == 200
    assert asked == [("169.254.100.1:9001", "t")]
    assert "warm: zone=use2-az1" in warm_lines(caplog)


def _fail(*args, **kwargs):
    raise RuntimeError(PLANTED)


@pytest.mark.parametrize(
    ("step", "target", "settings"),
    [
        ("model", "travel_guide.api.warm.get_embedder", {}),
        ("database_url", "travel_guide.aws.read_parameter", DEPLOYED),
        ("claude", "travel_guide.aws.prepare_sts", DEPLOYED),
        ("claude", "travel_guide.api.warm.get_claude", DEPLOYED),
    ],
)
def test_a_failed_step_is_a_fixed_503_logged_by_step_and_class(
    monkeypatch, caplog, step, target, settings
):
    monkeypatch.setattr(target, _fail)
    with caplog.at_level(logging.INFO):
        response = make_client(**settings).post("/api/warm")
    assert response.status_code == 503
    assert response.json() == {
        "code": "not_ready",
        "message": "The guide isn't ready. Please try again later.",
    }
    assert f"warm failed at {step}: RuntimeError" in caplog.text
    assert PLANTED not in caplog.text and PLANTED not in response.text


def test_a_failed_embed_is_logged_after_the_load_line(fakes, monkeypatch, caplog):
    embedder = fakes[0]
    monkeypatch.setattr(embedder, "embed", _fail)
    with caplog.at_level(logging.INFO):
        assert make_client().post("/api/warm").status_code == 503
    lines = warm_lines(caplog)
    assert lines[1].startswith("warm: load_ms=")
    assert lines[2] == "warm failed at model: RuntimeError"


def test_deployed_warm_without_a_region_fails_at_the_database_url(caplog):
    settings = {k: v for k, v in DEPLOYED.items() if k != "aws_region"}
    with caplog.at_level(logging.WARNING):
        assert make_client(**settings).post("/api/warm").status_code == 503
    assert "warm failed at database_url: ApiError" in caplog.text


def test_warm_through_the_gateway_logs_the_time_before_the_app_first(monkeypatch, caplog):
    now_ms = 1_766_448_000_000
    monkeypatch.setattr(before_app, "time", SimpleNamespace(time_ns=lambda: now_ms * 1_000_000))
    header = json.dumps({"timeEpoch": now_ms - 812, "http": {"sourceIp": "203.0.113.9"}})
    with caplog.at_level(logging.INFO):
        response = make_client().post("/api/warm", headers={before_app.HEADER: header})
    assert response.status_code == 200
    assert warm_lines(caplog)[:2] == ["warm: before_app_ms=812", "warm: zone=-"]
    assert "203.0.113.9" not in caplog.text
