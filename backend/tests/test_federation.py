"""Claude sign-in by federation: the real SDK against a fake server, no network (ADR 0015).

These pin how anthropic 2.21 behaves, since federation is a beta feature: how many token
exchanges and Messages calls each case costs, and which of our errors each failure becomes.
"""

from datetime import date

import anthropic
import httpx2
import pytest
from anthropic.lib.credentials import WorkloadIdentityError
from fakes import hit

from travel_guide import answer as a
from travel_guide import aws, limits
from travel_guide.config import Federation

FED = Federation("fdrl_test", "org-test", "svac_test", "wrkspc_test")
MESSAGE = {
    "id": "msg_1",
    "type": "message",
    "role": "assistant",
    "model": "claude-haiku-5-5",
    "content": [{"type": "text", "text": "Halifax has chowder [1]."}],
    "stop_reason": "end_turn",
    "stop_sequence": None,
    "usage": {"input_tokens": 10, "output_tokens": 5},
}
MODELS = {"data": [], "has_more": False, "first_id": None, "last_id": None}
TOKEN = {"access_token": "sk-ant-oat01-test", "expires_in": 3600, "token_type": "Bearer"}


class FakeApi:
    """Answers the token exchange and Messages with the given statuses, counting each; Models
    (warmdb's sign-in) is counted apart, in models_calls."""

    def __init__(self, exchange: int = 200, messages: int = 200, models: int = 200) -> None:
        self.statuses = {"/v1/oauth/token": exchange, "/v1/messages": messages}
        self.calls = {path: 0 for path in self.statuses}
        self.bodies: list[bytes] = []
        self.models, self.models_calls = models, 0

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        if path == "/v1/models":
            self.models_calls += 1
            body = MODELS if self.models == 200 else {"error": {"type": "permission_error"}}
            return httpx2.Response(self.models, json=body)
        self.calls[path] += 1
        status = self.statuses[path]
        if path == "/v1/oauth/token":
            self.bodies.append(request.content)
            body = TOKEN if status == 200 else {"error": {"type": "authentication_error"}}
        else:
            body = MESSAGE if status == 200 else {"error": {"type": "authentication_error"}}
        return httpx2.Response(status, json=body)

    def client(self) -> anthropic.Anthropic:
        transport = httpx2.MockTransport(self.handle)
        credentials = a.federation_credentials(FED, "us-east-2", httpx2.Client(transport=transport))
        return anthropic.Anthropic(
            credentials=credentials,
            http_client=anthropic.DefaultHttpxClient(transport=transport),
            max_retries=0,
        )


@pytest.fixture(autouse=True)
def _fake_sts(monkeypatch):
    monkeypatch.setattr(aws, "identity_token", lambda region: "sts-token")


def ask(client):
    return a.ask_claude(client, "claude-haiku-5-5", "q", [], [hit(1)], date(2026, 12, 21))


def test_one_exchange_serves_several_questions_and_sends_the_ids():
    api = FakeApi()
    client = api.client()
    ask(client)
    ask(client)
    assert api.calls == {"/v1/oauth/token": 1, "/v1/messages": 2}
    body = api.bodies[0].decode()
    for value in ("fdrl_test", "org-test", "svac_test", "wrkspc_test", "sts-token"):
        assert value in body


def test_a_refused_messages_call_is_not_resent_and_the_next_question_signs_in_again():
    api = FakeApi(messages=401)
    client = api.client()
    with pytest.raises(a.ClaudeFailed):
        ask(client)
    assert api.calls == {"/v1/oauth/token": 1, "/v1/messages": 1}
    with pytest.raises(a.ClaudeFailed):
        ask(client)
    assert api.calls == {"/v1/oauth/token": 2, "/v1/messages": 2}


def test_a_refused_exchange_is_tried_once_more_then_fails_without_calling_claude():
    api = FakeApi(exchange=401)
    with pytest.raises(a.ClaudeFailed):
        ask(api.client())
    assert api.calls == {"/v1/oauth/token": 2, "/v1/messages": 0}


def test_an_exchange_outage_is_worth_retrying():
    api = FakeApi(exchange=503)
    with pytest.raises(a.ClaudeUnavailable):
        ask(api.client())
    assert api.calls["/v1/messages"] == 0


def unavailable(region):
    raise aws.TokenUnavailable("STS unavailable")


def refused(region):
    raise anthropic.CredentialsError("AWS refused the identity token")


@pytest.mark.parametrize(
    ("token", "error"), [(unavailable, a.ClaudeUnavailable), (refused, a.ClaudeFailed)]
)
def test_sts_failures_map_to_our_errors(token, error, monkeypatch):
    monkeypatch.setattr(aws, "identity_token", token)
    api = FakeApi()
    with pytest.raises(error):
        ask(api.client())
    assert api.calls == {"/v1/oauth/token": 0, "/v1/messages": 0}


class Raising:
    def __init__(self, exc):
        self.exc = exc
        self.messages = self

    def create(self, **kwargs):
        raise self.exc


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, a.ClaudeFailed),
        (401, a.ClaudeFailed),
        (403, a.ClaudeFailed),
        (None, a.ClaudeFailed),
        (429, a.ClaudeUnavailable),
        (502, a.ClaudeUnavailable),
    ],
)
def test_exchange_errors_by_status(status, error):
    with pytest.raises(error):
        ask(Raising(WorkloadIdentityError("refused", status_code=status)))


def test_the_token_is_asked_for_in_the_lambdas_region(monkeypatch):
    regions = []
    monkeypatch.setattr(aws, "identity_token", lambda region: regions.append(region) or "t")
    ask(FakeApi().client())
    assert regions == ["us-east-2"]


@pytest.mark.parametrize(
    ("elapsed", "federated", "expected"),
    [
        (1.0, False, limits.CLAUDE_TIMEOUT_S),
        (1.0, True, limits.CLAUDE_TIMEOUT_S),
        (8.0, True, 7.0),
        (10.5, True, None),
        (10.5, False, limits.CLAUDE_TIMEOUT_S),
        (20.5, False, None),
    ],
)
def test_claude_timeout_fits_the_time_left(elapsed, federated, expected):
    assert a.claude_timeout(elapsed, federated) == expected


def test_a_sign_in_fetches_the_token_the_next_question_uses():
    api = FakeApi()
    client = api.client()
    a.sign_in(client)
    assert api.calls == {"/v1/oauth/token": 1, "/v1/messages": 0}
    assert api.models_calls == 1
    ask(client)
    assert api.calls == {"/v1/oauth/token": 1, "/v1/messages": 1}  # no second exchange


@pytest.mark.parametrize(
    ("api", "error"),
    [
        (FakeApi(exchange=503), a.ClaudeUnavailable),
        (FakeApi(exchange=401), a.ClaudeFailed),
        (FakeApi(models=403), a.ClaudeFailed),
        (FakeApi(models=529), a.ClaudeUnavailable),
    ],
)
def test_sign_in_failures_map_like_a_questions(api, error):
    with pytest.raises(error):
        a.sign_in(api.client())
    assert api.calls["/v1/messages"] == 0


@pytest.mark.parametrize(
    ("token", "error"), [(unavailable, a.ClaudeUnavailable), (refused, a.ClaudeFailed)]
)
def test_sign_in_sts_failures_map_to_our_errors(token, error, monkeypatch):
    monkeypatch.setattr(aws, "identity_token", token)
    api = FakeApi()
    with pytest.raises(error):
        a.sign_in(api.client())
    assert api.models_calls == 0
