"""Error translation across every dialect the gateway emits.

Said "all three dialects" until a FOURTH was measured: a flat ``error``
string with the machine-readable fields as TOP-LEVEL SIBLINGS
(``code``/``reason``/``retryable``) rather than nested. The three-dialect
framing is what hid it -- a string ``error`` was treated as meaning the
response carried no structure.
"""

from __future__ import annotations

import json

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


# -- the FLAT dialect with top-level siblings --------------------------
#
# A fourth dialect: `error` is a STRING, and the machine-readable fields sit
# BESIDE it (`code` / `reason` / `retryable`) rather than inside it. The reader
# keyed its whole decision on `error` being a Mapping, so a string `error` was
# treated as meaning the response carried no structure at all.
#
# These call `error_from_response` directly rather than routing the mock
# gateway. That is not convenience: the gateway refuses to mock a path absent
# from the pinned contract -- "a test must not assert behaviour for an
# unpublished operation" -- and these are assertions about a BODY SHAPE, which
# has nothing to do with which path returned it. Disabling that guard to test a
# body would trade a real control for a fake route. One end-to-end arm below
# uses a published path to prove the wiring.


def _flat(status, body):
    return error_from_response(status, {}, body, json.dumps(body))


def test_a_flat_retryable_false_beats_a_transient_status():
    """The webhooks-disabled handler, verbatim in shape: app.py:13584.

    503 is in RETRYABLE_STATUSES, so before this was read the SDK reported
    retryable=True while the server had explicitly said False -- fail-OPEN
    toward retry, against a handler whose own docstring says "retrying this
    never helps".

    Note that `test_server_retryable_false_overrides_a_transient_status` above
    asserts THIS EXACT PROPERTY and passed throughout, because it exercises
    the canonical envelope -- the one dialect that implemented it. A property
    can be named by a green test and still be broken on every path that test
    does not take.
    """
    exc = _flat(503, {
        "error": "Webhooks are not enabled.",
        "code": "WEBHOOKS_DISABLED",
        "detail": "not transient: the backing tables are not present",
        "retryable": False,
    })
    assert isinstance(exc, eventium.ServiceUnavailableError)
    assert exc.retryable is False, "the server said False on a 503"
    assert exc.retryable_stated is True
    assert exc.code == "WEBHOOKS_DISABLED"


def test_a_flat_retryable_true_is_stated_not_merely_guessed():
    """The positive control the previous arm needs.

    Without it, an implementation that hard-coded retryable=False for the flat
    dialect would pass. 503 is deliberately reused so the OUTCOME matches the
    status default while the PROVENANCE does not: `retryable_stated` is the
    only thing separating a field that was read from a guess that was lucky.
    """
    exc = _flat(503, {
        "error": "Entitlement check unavailable",
        "reason": "atlas_entitlement_unverified",
        "retryable": True,
    })
    assert exc.retryable is True
    assert exc.retryable_stated is True


def test_a_machine_readable_reason_becomes_the_code():
    """The Atlas 403: a `reason` and NO `code` at all.

    Previously `code` fell back to the synthetic HTTP_403 and the reason was
    dropped entirely -- not even into `details` -- so a consumer could not
    distinguish a missing Atlas entitlement from any other 403.
    """
    exc = _flat(403, {
        "error": "Atlas access required",
        "reason": "atlas_entitlement_absent",
        "detail": "Atlas memory is a commercial entitlement",
    })
    assert isinstance(exc, eventium.PermissionDeniedError)
    assert exc.code == "atlas_entitlement_absent"
    assert exc.message == "Atlas access required"
    assert exc.details.get("detail") == "Atlas memory is a commercial entitlement"


@pytest.mark.parametrize(
    "prose",
    [
        "Daily limit reached",
        "Monthly limit reached",
        "Daily sandbox limit reached",
        "Heuristic fallback route.",
        "empty question",
        "not visible",
        "trigger not matched",
        "missing tool_name",
        "File URL not available (missing PI URL and S3 not configured).",
    ],
)
def test_a_PROSE_reason_is_NOT_promoted_to_the_code(prose):
    """The guard that makes the previous arm safe to have written.

    `reason` is overloaded. Measured across the backend it carries machine
    codes AND human sentences -- every string here taken from a handler
    verbatim. Promoting prose into `code` would put a sentence in the field
    consumers branch on, which is the same error the reader already refuses
    for Werkzeug's numeric `code`.

    It is PRESERVED rather than dropped, under details["reason"]: the server
    did say it, and discarding it to avoid misfiling it would lose information
    in order to fix a labelling problem.
    """
    exc = _flat(429, {"error": "no", "reason": prose})
    assert exc.code == "HTTP_429", "prose must not be presented as a machine code"
    assert exc.details.get("reason") == prose, "but it must not be lost either"


def test_an_explicit_code_WINS_over_a_machine_readable_reason():
    """Both spellings present and disagreeing: `code` is the better-named field.

    The one case where the two genuinely compete, so the precedence has to be
    a decision rather than whichever branch happens to run first.
    """
    exc = _flat(403, {"error": "no", "code": "EXPLICIT_CODE", "reason": "other_reason"})
    assert exc.code == "EXPLICIT_CODE"
    assert exc.details.get("reason") == "other_reason", "the loser is still kept"


def test_a_NESTED_retryable_still_wins_over_a_top_level_one():
    """The canonical envelope must not be weakened by the new top-level read.

    With both present the nested one is authoritative, because it is part of
    the versioned `eventium.error.v1` envelope and the top-level copy is not.
    """
    exc = _flat(503, {
        "error": {
            "schema_version": "eventium.error.v1",
            "code": "NESTED",
            "message": "nested wins",
            "retryable": False,
        },
        "retryable": True,
    })
    assert exc.retryable is False, "the nested envelope is authoritative"
    assert exc.code == "NESTED"


def test_a_NON_BOOLEAN_retryable_is_ignored_rather_than_coerced():
    """`"false"` the string is not False, and `0` is not a stated boolean.

    Truthiness would read the string "false" as True -- the worst available
    answer, since it is both wrong and sourced from the server. The reader
    requires an actual bool, so a malformed field falls back to the status
    default with retryable_stated left False, which is the honest report: the
    server did not state anything this client could use.
    """
    for bad in ("false", "true", 0, 1, None, [], {}):
        exc = _flat(503, {"error": "x", "retryable": bad})
        assert exc.retryable is True, f"{bad!r} must fall back to the 503 default"
        assert exc.retryable_stated is False, f"{bad!r} is not a stated boolean"


def test_the_client_is_ACTUALLY_WIRED_to_the_reader(gateway: MockGateway, client):
    """End-to-end on a published path, because the arms above bypass transport.

    Those arms prove the reader is right. This proves the client calls it --
    without which every one of them could pass while the raised exception came
    from somewhere else entirely.
    """
    gateway.route(
        "GET",
        "/api/me/scopes",
        status=403,
        json_body={"error": "Atlas access required", "reason": "atlas_entitlement_absent"},
    )
    with pytest.raises(eventium.PermissionDeniedError) as caught:
        client.me.scopes()
    assert caught.value.code == "atlas_entitlement_absent"
