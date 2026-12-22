"""SSM and STS calls with stubbed boto3 clients: no AWS, no credentials."""

import logging

import anthropic
import botocore.session
import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from travel_guide import aws, limits

SECRET = "neon-pooled-url-sentinel-0451"  # a stand-in; never a real URL shape (secret scan)


class FakeClient:
    """Records calls; returns `result` or raises it."""

    def __init__(self, result) -> None:
        self.result = result
        self.calls: list[dict] = []

    def _answer(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result

    get_parameter = get_web_identity_token = _answer


def client_error(code: str, status: int) -> ClientError:
    response = {"Error": {"Code": code, "Message": SECRET}, "ResponseMetadata": {}}
    response["ResponseMetadata"]["HTTPStatusCode"] = status
    return ClientError(response, "Op")


@pytest.fixture(autouse=True)
def _fresh_caches():
    aws.read_parameter.cache_clear()
    aws._client.cache_clear()
    yield
    aws.read_parameter.cache_clear()
    aws._client.cache_clear()


@pytest.fixture
def fake(monkeypatch):
    clients: dict[str, FakeClient] = {}
    monkeypatch.setattr(aws, "_client", lambda service, region: clients[service])
    return clients


def test_clients_are_short_unretried_and_sts_is_regional(monkeypatch):
    made = []
    monkeypatch.setattr("boto3.client", lambda service, **kw: made.append((service, kw)))
    aws._client("sts", "us-east-2")
    aws._client("ssm", "us-east-2")
    (_, sts), (_, ssm) = made
    assert sts["endpoint_url"] == "https://sts.us-east-2.amazonaws.com"
    assert ssm["endpoint_url"] is None
    config = sts["config"]
    assert (config.connect_timeout, config.read_timeout) == (
        limits.AWS_CONNECT_S,
        limits.AWS_READ_S,
    )
    assert config.retries["max_attempts"] == 0


def test_read_parameter_decrypts_and_keeps_the_value(fake):
    fake["ssm"] = FakeClient({"Parameter": {"Value": SECRET}})
    assert aws.read_parameter("/travel/db", "us-east-2") == SECRET
    assert aws.read_parameter("/travel/db", "us-east-2") == SECRET
    assert fake["ssm"].calls == [{"Name": "/travel/db", "WithDecryption": True}]


@pytest.mark.parametrize(
    "error", [client_error("AccessDeniedException", 400), EndpointConnectionError(endpoint_url="x")]
)
def test_read_failures_are_fixed_text_logged_by_code_and_retried(fake, error, caplog):
    fake["ssm"] = FakeClient(error)
    with pytest.raises(aws.ParameterUnavailable) as raised:
        aws.read_parameter("/travel/db", "us-east-2")
    assert SECRET not in str(raised.value) and SECRET not in caplog.text
    assert type(error).__name__ in caplog.text or "AccessDeniedException" in caplog.text
    fake["ssm"].result = {"Parameter": {"Value": SECRET}}
    assert aws.read_parameter("/travel/db", "us-east-2") == SECRET  # the failure wasn't kept


def test_identity_token_logs_its_time_but_not_the_token(fake, caplog):
    fake["sts"] = FakeClient({"WebIdentityToken": SECRET, "Expiration": None})
    with caplog.at_level(logging.INFO):
        aws.identity_token("us-east-2")
    assert "sts token ms=" in caplog.text
    assert SECRET not in caplog.text


def test_forget_parameters_makes_the_next_read_ask_ssm_again(fake):
    fake["ssm"] = FakeClient({"Parameter": {"Value": SECRET}})
    aws.read_parameter("/travel/db", "us-east-2")
    aws.read_parameter("/travel/db", "us-east-2")
    aws.forget_parameters()
    aws.read_parameter("/travel/db", "us-east-2")
    assert len(fake["ssm"].calls) == 2


def test_identity_token_asks_for_the_claude_audience(fake):
    fake["sts"] = FakeClient({"WebIdentityToken": "jwt", "Expiration": None})
    assert aws.identity_token("us-east-2") == "jwt"
    assert fake["sts"].calls == [
        {
            "Audience": ["https://api.anthropic.com"],
            "SigningAlgorithm": "RS256",
            "DurationSeconds": 300,
        }
    ]


@pytest.mark.parametrize(
    ("error", "raised"),
    [
        (client_error("AccessDenied", 403), anthropic.CredentialsError),
        (
            client_error("OutboundWebIdentityFederationDisabledException", 403),
            anthropic.CredentialsError,
        ),
        (client_error("Throttling", 400), aws.TokenUnavailable),
        (client_error("ServiceUnavailable", 503), aws.TokenUnavailable),
        (EndpointConnectionError(endpoint_url="x"), aws.TokenUnavailable),
    ],
)
def test_identity_token_failures(fake, error, raised, caplog):
    fake["sts"] = FakeClient(error)
    with caplog.at_level(logging.WARNING), pytest.raises(raised):
        aws.identity_token("us-east-2")
    assert SECRET not in caplog.text


def test_the_installed_botocore_has_both_operations():
    session = botocore.session.get_session()
    assert "GetWebIdentityToken" in session.get_service_model("sts").operation_names
    assert "GetParameter" in session.get_service_model("ssm").operation_names
