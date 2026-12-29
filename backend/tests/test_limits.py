"""The time limits in limits.py fit inside the gateway's 30 seconds (ADR 0015 amendment)."""

from travel_guide import limits as t
from travel_guide.answer import EXCHANGE_TIMEOUT, MODELS_TIMEOUT


def test_the_request_fits_inside_the_gateway_limit():
    assert t.BEFORE_APP_S + t.REQUEST_BUDGET_S + t.RESPONSE_S <= t.GATEWAY_LIMIT_S


def test_claude_still_gets_its_minimum_after_the_sign_in_reserve():
    assert t.SIGNIN_RESERVE_S + t.MIN_CLAUDE_S < t.REQUEST_BUDGET_S
    assert t.MIN_CLAUDE_S <= t.CLAUDE_TIMEOUT_S


def test_the_sign_in_fits_its_reserve():
    sts = t.AWS_CONNECT_S + t.AWS_READ_S
    exchange = t.EXCHANGE_CONNECT_S + t.EXCHANGE_WRITE_S + t.EXCHANGE_READ_S
    # At least 1 s spare for loading the STS client.
    assert sts + exchange + 1 <= t.SIGNIN_RESERVE_S


def test_a_late_refund_fits_in_the_response_time():
    assert t.REFUND_CONNECT_S <= t.RESPONSE_S


def test_the_exchange_client_uses_these_limits():
    assert (EXCHANGE_TIMEOUT.connect, EXCHANGE_TIMEOUT.write, EXCHANGE_TIMEOUT.read) == (
        t.EXCHANGE_CONNECT_S,
        t.EXCHANGE_WRITE_S,
        t.EXCHANGE_READ_S,
    )


def test_warmdb_still_fits_when_its_sign_in_starts_at_the_latest():
    models = t.MODELS_CONNECT_S + t.MODELS_WRITE_S + t.MODELS_READ_S
    # The sign-in (STS and the exchange, within the reserve) and the Models request.
    end = t.LATEST_SIGNIN_S + t.SIGNIN_RESERVE_S + models
    assert t.BEFORE_APP_S + end + t.RESPONSE_S <= t.GATEWAY_LIMIT_S
    assert t.LATEST_SIGNIN_S > 0


def test_the_models_request_uses_these_limits():
    assert (MODELS_TIMEOUT.connect, MODELS_TIMEOUT.write, MODELS_TIMEOUT.read) == (
        t.MODELS_CONNECT_S,
        t.MODELS_WRITE_S,
        t.MODELS_READ_S,
    )
