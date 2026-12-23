"""The AWS calls the deployed app makes: the Neon URL from SSM, a sign-in token from STS, and the
zone ID from Lambda's metadata endpoint.

Used only on Lambda (ADR 0006 and 0015 amendments of 2026-12-21); local runs set DATABASE_URL and
ANTHROPIC_API_KEY instead and never import boto3. The region and endpoint come from the caller;
this module reads no environment. Calls are short and never retried, so a hung AWS call can't eat
the gateway's 30 seconds; the visitor retries instead. Logs hold AWS error codes, status codes and
class names, never a parameter value or a token (ADR 0009).
"""

import http.client
import json
import logging
import re
import time
from functools import cache
from typing import Any

import anthropic

from travel_guide.limits import AWS_CONNECT_S, AWS_READ_S, METADATA_TIMEOUT_S

AUDIENCE = "https://api.anthropic.com"
TOKEN_SECONDS = 300  # STS's default; the SDK exchanges it at once
# docs.aws.amazon.com/lambda/latest/dg/configuration-metadata-endpoint.html
METADATA_PATH = "/2026-01-15/metadata/execution-environment"
_ZONE_ID = re.compile(r"[a-z0-9-]{1,32}")  # such as use2-az1

logger = logging.getLogger(__name__)


class ParameterUnavailable(RuntimeError):
    """The setting couldn't be read from SSM. Fixed message; never the name or value."""


class TokenUnavailable(RuntimeError):
    """STS couldn't issue a token right now (network, throttling, 5xx): worth retrying later."""


@cache
def _client(service: str, region: str) -> Any:
    import boto3  # here, so local runs and the CLIs never load it
    from botocore.config import Config

    config = Config(
        connect_timeout=AWS_CONNECT_S, read_timeout=AWS_READ_S, retries={"max_attempts": 0}
    )
    # GetWebIdentityToken isn't served by the global STS endpoint, so name the regional one.
    endpoint = f"https://sts.{region}.amazonaws.com" if service == "sts" else None
    return boto3.client(service, region_name=region, endpoint_url=endpoint, config=config)


def _code(exc: Exception) -> str:
    """An AWS error code such as AccessDenied, or the exception's class name."""
    response = getattr(exc, "response", None) or {}
    return response.get("Error", {}).get("Code") or type(exc).__name__


def _status(exc: Exception) -> int:
    response = getattr(exc, "response", None) or {}
    return response.get("ResponseMetadata", {}).get("HTTPStatusCode") or 0


@cache  # successes only: a raised exception isn't cached, so the next request tries again
def read_parameter(name: str, region: str) -> str:
    """A SecureString parameter, decrypted. Kept until forget_parameters() or a new process."""
    from botocore.exceptions import BotoCoreError, ClientError

    try:
        response = _client("ssm", region).get_parameter(Name=name, WithDecryption=True)
    except (BotoCoreError, ClientError) as exc:
        logger.warning("ssm read failed: %s", _code(exc))
        raise ParameterUnavailable("Could not read a setting") from None
    return response["Parameter"]["Value"]


def forget_parameters() -> None:
    """Drop the kept values, so the next read_parameter asks SSM again (a changed password)."""
    read_parameter.cache_clear()


def prepare_sts(region: str) -> None:
    """Build the STS client (boto3 loads its service description) without calling STS."""
    _client("sts", region)


@cache  # a copy never moves zone; a failure is logged once and not tried again on this copy
def zone_id(api: str | None, token: str | None) -> str | None:
    """The Availability Zone ID this copy runs in (such as use2-az1), or None.

    None without a request when the endpoint isn't set (local runs). On any failure, a warning
    with the status code or exception class only: an http.client message can quote the request.
    """
    if not (api and token):
        return None
    try:
        conn = http.client.HTTPConnection(api, timeout=METADATA_TIMEOUT_S)
        try:
            conn.request("GET", METADATA_PATH, headers={"Authorization": f"Bearer {token}"})
            response = conn.getresponse()
            body = response.read(4096)
        finally:
            conn.close()
        if response.status != 200:
            logger.warning("zone lookup failed: status %d", response.status)
            return None
        zone = json.loads(body).get("AvailabilityZoneID")
    except Exception as exc:
        logger.warning("zone lookup failed: %s", type(exc).__name__)
        return None
    if not isinstance(zone, str) or not _ZONE_ID.fullmatch(zone):
        logger.warning("zone lookup failed: unexpected value")
        return None
    return zone


def identity_token(region: str) -> str:
    """A short-lived token, signed by AWS, naming this Lambda's IAM role, for the Claude API.

    A setup fault (federation off for the account, permission missing) raises CredentialsError,
    which the SDK passes through as a permanent failure; anything else raises TokenUnavailable,
    which the SDK reports as a connection error (worth retrying).
    """
    from botocore.exceptions import BotoCoreError, ClientError

    started = time.perf_counter()  # includes loading boto3 on the first call
    try:
        response = _client("sts", region).get_web_identity_token(
            Audience=[AUDIENCE], SigningAlgorithm="RS256", DurationSeconds=TOKEN_SECONDS
        )
    except ClientError as exc:
        code, status = _code(exc), _status(exc)
        logger.warning("sts token failed: %s", code)
        if status >= 500 or code in ("Throttling", "ThrottlingException", "RequestLimitExceeded"):
            raise TokenUnavailable("STS unavailable") from None
        raise anthropic.CredentialsError("AWS refused the identity token") from None
    except BotoCoreError as exc:
        logger.warning("sts token failed: %s", _code(exc))
        raise TokenUnavailable("STS unreachable") from None
    logger.info("sts token ms=%d", (time.perf_counter() - started) * 1000)
    return response["WebIdentityToken"]
