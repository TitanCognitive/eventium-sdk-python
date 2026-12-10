"""Error translation across all three dialects the gateway emits."""

from __future__ import annotations

import httpx
import pytest
from conftest import (
    LIVE_401_BAD_KEY,
    LIVE_401_NO_CREDENTIAL,
    LIVE_405_UNROUTED,
    MockGateway,
    canonical_error,
)

import eventium
from eventium._errors import error_from_response, parse_retry_after

# -- the canonical envelope -------------------------------------------


def test_canonical_envelope_is_fully_parsed(gateway: MockGateway, client):
    gateway.route(
        "GET",
        "/api/me/scopes",
        status=403,
        json_body=canonical_error(
            "SCOPE_NOT_PERMITTED",
            "This key may not read workspace scopes",
            capability="workspace_read",
            details={"required_scope": "workspace:read"},
        ),
    )
    with pytest.raises(eventium.PermissionDeniedError) as caught:
        client.me.scopes()
    exc = caught.value
    assert exc.status_code == 403
    assert exc.code == "SCOPE_NOT_PERMITTED"
    assert exc.message == "This key may not read workspace scopes"
    assert exc.capability == "workspace_read"
    assert exc.details == {"required_scope": "workspace:read"}
    assert exc.request_id == "11111111-2222-3333-4444-555555555555"
    assert exc.retryable is False
    assert exc.retryable_stated is True


def test_server_retryable_true_overrides_the_status_default(gateway: MockGateway, client):
    # 400 is not in the SDK's transient set, but the server is the authority.
    gateway.route(
        "GET",
        "/api/me/scopes",
        status=400,
        json_body=canonical_error("TRANSIENT_VALIDATION", "try again", retryable=True),
    )
    with pytest.raises(eventium.BadRequestError) as caught:
        client.me.scopes()
    assert caught.value.retryable is True
    assert caught.value.retryable_stated is True


def test_server_retryable_false_overrides_a_transient_status(gateway: MockGateway, client):
    gateway.route(
        "GET",
        "/api/me/scopes",
        status=503,
        json_body=canonical_error(
            "PLAN_LIMITS_NOT_CONFIGURED", "Plan limits not configured", retryable=False
        ),
    )
    with pytest.raises(eventium.ServiceUnavailableError) as caught:
        client.me.scopes()
    exc = caught.value
    # This is the real production case: a 503 that is a fail-closed gate, not
    # an outage. Treating it as transient would retry forever.
    assert exc.retryable is False
    assert exc.retryable_stated is True


# -- the credential-layer dialect -------------------------------------


def test_flat_error_string_becomes_an_authentication_error(gateway: MockGateway, client):
    gateway.route("GET", "/api/me/scopes", status=401, json_body=LIVE_401_BAD_KEY)
    with pytest.raises(eventium.AuthenticationError) as caught:
        client.me.scopes()
    exc = caught.value
    assert exc.message == "Invalid API key"
    # No machine code was supplied, so a synthetic one is used and is clearly
    # synthetic rather than looking like a server code.
    assert exc.code == "HTTP_401"
    assert exc.retryable is False
    assert exc.retryable_stated is False


def test_missing_credential_dialect(gateway: MockGateway, client):
    gateway.route("GET", "/api/me/scopes", status=401, json_body=LIVE_401_NO_CREDENTIAL)
    with pytest.raises(eventium.AuthenticationError) as caught:
        client.me.scopes()
    assert caught.value.message == "Missing bearer token or API key"


def test_detail_field_is_preserved_in_details(gateway: MockGateway, client):
    gateway.route(
        "GET",
        "/api/me/scopes",
        status=403,
        json_body={
            "error": "Sandbox key issuance is not authorized for anonymous callers",
            "detail": "Configure SANDBOX_ISSUER_SECRET and send X-Sandbox-Secret",
        },
    )
    with pytest.raises(eventium.PermissionDeniedError) as caught:
        client.me.scopes()
    assert "SANDBOX_ISSUER_SECRET" in caught.value.details["detail"]


# -- the routing dialect ----------------------------------------------


def test_werkzeug_numeric_code_is_not_presented_as_an_error_code():
    exc = error_from_response(405, {}, LIVE_405_UNROUTED, None)
    assert exc.status_code == 405
    # "code": 405 in the body is the status, not a machine-readable code.
    assert exc.code == "HTTP_405"
    assert exc.message == "The method is not allowed for the requested URL."


# -- status to class mapping ------------------------------------------


@pytest.mark.parametrize(
    "status,expected",
    [
        (400, eventium.BadRequestError),
        (401, eventium.AuthenticationError),
        (403, eventium.PermissionDeniedError),
        (404, eventium.NotFoundError),
        (409, eventium.ConflictError),
        (422, eventium.UnprocessableEntityError),
        (429, eventium.RateLimitError),
        (500, eventium.ServerError),
        (502, eventium.ServerError),
        (503, eventium.ServiceUnavailableError),
        (504, eventium.ServerError),
        (418, eventium.APIStatusError),
    ],
)
def test_status_maps_to_the_documented_exception(status, expected):
    exc = error_from_response(status, {}, {"error": "x"}, None)
    assert isinstance(exc, expected)
    assert exc.status_code == status


def test_every_api_error_is_an_eventium_error():
    exc = error_from_response(500, {}, None, "boom")
    assert isinstance(exc, eventium.EventiumError)


def test_non_json_body_is_quoted_in_the_message():
    exc = error_from_response(502, {}, None, "<html>bad gateway</html>")
    assert "bad gateway" in exc.message
    assert exc.body == "<html>bad gateway</html>"


def test_empty_body_still_produces_a_usable_message():
    exc = error_from_response(500, {}, None, "")
    assert exc.message == "HTTP 500"


def test_request_id_falls_back_to_the_response_header():
    exc = error_from_response(500, {"X-Request-Id": "hdr-123"}, {"error": "x"}, None)
    assert exc.request_id == "hdr-123"


# -- Retry-After ------------------------------------------------------


@pytest.mark.parametrize("raw,expected", [("12", 12.0), ("0", 0.0), (" 3.5 ", 3.5)])
def test_retry_after_seconds_is_parsed(raw, expected):
    assert parse_retry_after(raw) == expected


@pytest.mark.parametrize(
    "raw", [None, "", "-1", "soon", "Wed, 21 Oct 2026 07:28:00 GMT"]
)
def test_unusable_retry_after_is_ignored(raw):
    # The HTTP-date form is deliberately not honoured; acting on it means
    # trusting the client clock.
    assert parse_retry_after(raw) is None


def test_rate_limit_error_exposes_retry_after(gateway: MockGateway, client):
    gateway.route(
        "GET",
        "/api/me/scopes",
        status=429,
        json_body=canonical_error("RATE_LIMITED", "slow down", retryable=True),
        headers={"Retry-After": "7"},
    )
    with pytest.raises(eventium.RateLimitError) as caught:
        client.me.scopes()
    assert caught.value.retry_after == 7.0


# -- transport failures ------------------------------------------------


def test_connection_failure_becomes_api_connection_error():
    def explode(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route to host")

    with eventium.Eventium(
        api_key="evk_x",
        base_url="https://api.eventium.test",
        transport=httpx.MockTransport(explode),
        max_retries=0,
    ) as client:
        with pytest.raises(eventium.APIConnectionError) as caught:
            client.health.check()
    assert not isinstance(caught.value, eventium.APITimeoutError)
    assert "no route to host" in str(caught.value)


def test_timeout_becomes_api_timeout_error():
    def explode(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("read timed out")

    with eventium.Eventium(
        api_key="evk_x",
        base_url="https://api.eventium.test",
        transport=httpx.MockTransport(explode),
        max_retries=0,
    ) as client:
        with pytest.raises(eventium.APITimeoutError):
            client.health.check()


def test_non_json_success_body_is_a_validation_error(gateway: MockGateway, client):
    gateway.route("GET", "/api/health", status=200, text="not json at all")
    with pytest.raises(eventium.APIResponseValidationError) as caught:
        client.health.check()
    assert "non-JSON" in str(caught.value)


def test_json_array_where_an_object_was_required_is_a_validation_error(
    gateway: MockGateway, client
):
    gateway.route("GET", "/api/health", status=200, json_body=[1, 2, 3])
    with pytest.raises(eventium.APIResponseValidationError):
        client.health.check()
