"""SSM, STS and metadata endpoint calls with stubbed clients: no AWS, no credentials."""

import logging
from types import SimpleNamespace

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


def test_prepare_sts_builds_the_client_without_calling_it(fake):
    fake["sts"] = FakeClient(AssertionError("no STS call"))
    aws.prepare_sts("us-east-2")
    assert fake["sts"].calls == []


# The zone lookup, against a fake http.client connection: no network.
TOKEN = "metadata-token-sentinel-7"
API = "169.254.100.1:9001"


class FakeConnection:
    """Stands in for http.client.HTTPConnection; replies with `result` or raises it."""

    made: list["FakeConnection"] = []
    result: object = None  # set by the fixture

    def __init__(self, host, timeout):
        self.host, self.timeout = host, timeout
        self.requests: list[tuple] = []
        self.closed = False
        FakeConnection.made.append(self)

    def request(self, method, path, headers):
        self.requests.append((method, path, headers))
        if isinstance(self.result, BaseException):
            raise self.result

    def getresponse(self):
        status, body = self.result
        return SimpleNamespace(status=status, read=lambda n: body[:n])

    def close(self):
        self.closed = True


@pytest.fixture
def metadata(monkeypatch):
    FakeConnection.made = []
    FakeConnection.result = (200, b'{"AvailabilityZoneID": "use2-az1", "Later": 1}')
    monkeypatch.setattr(aws.http.client, "HTTPConnection", FakeConnection)
    aws.zone_id.cache_clear()
    yield FakeConnection
    aws.zone_id.cache_clear()


def test_zone_id_asks_the_endpoint_once_per_copy(metadata):
    assert aws.zone_id(API, TOKEN) == "use2-az1"
    assert aws.zone_id(API, TOKEN) == "use2-az1"
    (conn,) = metadata.made
    assert (conn.host, conn.timeout) == (API, limits.METADATA_TIMEOUT_S)
    assert conn.requests == [
        ("GET", aws.METADATA_PATH, {"Authorization": f"Bearer {TOKEN}"}),
    ]
    assert aws.METADATA_PATH == "/2026-01-15/metadata/execution-environment"
    assert conn.closed


@pytest.mark.parametrize(("api", "token"), [(None, TOKEN), (API, None), (None, None)])
def test_zone_id_unset_endpoint_sends_nothing(metadata, api, token, caplog):
    assert aws.zone_id(api, token) is None
    assert metadata.made == [] and caplog.text == ""


@pytest.mark.parametrize(
    ("result", "logged"),
    [
        (TimeoutError(f"timed out sending {TOKEN}"), "TimeoutError"),
        (ConnectionRefusedError(TOKEN), "ConnectionRefusedError"),
        ((401, b'{"message": "bad token"}'), "status 401"),
        ((200, b"not json"), "JSONDecodeError"),
        ((200, b"[1, 2]"), "AttributeError"),
        ((200, b"{}"), "unexpected value"),
        ((200, b'{"AvailabilityZoneID": "USE2 az1; x"}'), "unexpected value"),
        ((200, b'{"AvailabilityZoneID": 7}'), "unexpected value"),
        ((200, b'{"AvailabilityZoneID": "' + b"a" * 40 + b'"}'), "unexpected value"),
    ],
)
def test_zone_id_failure_is_none_logged_once_without_the_token(metadata, result, logged, caplog):
    metadata.result = result
    with caplog.at_level(logging.WARNING):
        assert aws.zone_id(API, TOKEN) is None
        assert aws.zone_id(API, TOKEN) is None  # not tried again on this copy
    assert len(metadata.made) == 1
    assert caplog.text.count("zone lookup failed") == 1
    assert logged in caplog.text
    assert TOKEN not in caplog.text
