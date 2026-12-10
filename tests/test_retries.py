"""Retry behaviour: what is replayed, what is not, and how long it waits."""

from __future__ import annotations

import httpx
import pytest
from conftest import MockGateway, canonical_error

import eventium
from eventium._base import RetryPolicy, should_retry_connection, should_retry_status
from eventium._errors import error_from_response


def _fast_policy(max_retries: int = 3) -> RetryPolicy:
    return RetryPolicy(
        max_retries=max_retries,
        initial_backoff=0.001,
        max_backoff=0.002,
        max_retry_after=0.01,
    )


# -- the decision table ------------------------------------------------


def test_safe_method_is_retried_on_a_transient_status():
    exc = error_from_response(503, {}, None, "")
    assert should_retry_status(exc, method="GET", idempotency_key=None) is True


def test_post_is_not_retried_on_a_bare_transient_status():
    # The request may already have been applied. A silent duplicate is worse
    # than an error the caller can see.
    exc = error_from_response(503, {}, None, "")
    assert should_retry_status(exc, method="POST", idempotency_key=None) is False


def test_post_is_retried_when_the_server_states_retryable():
    exc = error_from_response(
        503, {}, canonical_error("UPSTREAM_BUSY", "busy", retryable=True), None
    )
    assert should_retry_status(exc, method="POST", idempotency_key=None) is True


def test_post_is_retried_when_an_idempotency_key_was_supplied():
    exc = error_from_response(503, {}, None, "")
    assert should_retry_status(exc, method="POST", idempotency_key="abc") is True


def test_server_stated_not_retryable_blocks_a_retry_even_for_get():
    exc = error_from_response(
        503, {}, canonical_error("PLAN_LIMITS_NOT_CONFIGURED", "gate", retryable=False), None
    )
    assert should_retry_status(exc, method="GET", idempotency_key=None) is False


@pytest.mark.parametrize("status", [400, 401, 403, 404, 409, 422])
def test_client_errors_are_not_retried(status):
    exc = error_from_response(status, {}, None, "")
    assert should_retry_status(exc, method="GET", idempotency_key=None) is False


@pytest.mark.parametrize("status", [408, 425, 429, 500, 502, 503, 504])
def test_transient_statuses_are_retried_for_get(status):
    exc = error_from_response(status, {}, None, "")
    assert should_retry_status(exc, method="GET", idempotency_key=None) is True


def test_connection_failures_follow_the_same_rule():
    assert should_retry_connection(method="GET", idempotency_key=None) is True
    assert should_retry_connection(method="DELETE", idempotency_key=None) is False
    assert should_retry_connection(method="DELETE", idempotency_key="k") is True


# -- backoff -----------------------------------------------------------


def test_backoff_is_bounded_and_jittered():
    policy = RetryPolicy(max_retries=5, initial_backoff=0.5, max_backoff=8.0)
    draws = [policy.sleep_seconds(attempt) for attempt in range(6) for _ in range(40)]
    assert all(0.0 <= d <= 8.0 for d in draws)
    # Full jitter: the draws must not all be the ceiling, or they would not
    # spread a thundering herd out at all.
    assert len({round(d, 6) for d in draws}) > 10


def test_backoff_ceiling_grows_exponentially_then_caps():
    policy = RetryPolicy(max_retries=10, initial_backoff=1.0, max_backoff=4.0)
    assert max(policy.sleep_seconds(0) for _ in range(200)) <= 1.0
    assert max(policy.sleep_seconds(1) for _ in range(200)) <= 2.0
    assert max(policy.sleep_seconds(9) for _ in range(200)) <= 4.0


def test_retry_after_is_honoured_exactly_when_within_the_cap():
    policy = RetryPolicy(max_retry_after=30.0)
    assert policy.sleep_seconds(0, retry_after=7.0) == 7.0


def test_an_excessive_retry_after_falls_back_to_backoff():
    # Blocking the caller's thread for ten minutes is not politeness.
    policy = RetryPolicy(initial_backoff=0.5, max_backoff=8.0, max_retry_after=30.0)
    assert policy.sleep_seconds(0, retry_after=600.0) <= 0.5


# -- end to end --------------------------------------------------------


def test_transient_failures_are_retried_until_success(gateway: MockGateway):
    gateway.route_sequence(
        "GET",
        "/api/me/scopes",
        [(503, {"error": "down"}), (503, {"error": "down"}), (200, {"scopes": []})],
    )
    with eventium.Eventium(
        api_key="evk_x",
        base_url="https://api.eventium.test",
        transport=gateway.transport(),
        retry=_fast_policy(),
    ) as client:
        client.me.scopes()
    assert gateway.count("GET", "/api/me/scopes") == 3


def test_retries_are_bounded_and_the_last_error_is_raised(gateway: MockGateway):
    gateway.route("GET", "/api/me/scopes", status=503, json_body={"error": "still down"})
    with eventium.Eventium(
        api_key="evk_x",
        base_url="https://api.eventium.test",
        transport=gateway.transport(),
        retry=_fast_policy(max_retries=2),
    ) as client:
        with pytest.raises(eventium.ServiceUnavailableError):
            client.me.scopes()
    assert gateway.count("GET", "/api/me/scopes") == 3  # 1 attempt + 2 retries


def test_max_retries_zero_sends_exactly_one_request(gateway: MockGateway, client):
    gateway.route("GET", "/api/me/scopes", status=503, json_body={"error": "down"})
    with pytest.raises(eventium.ServiceUnavailableError):
        client.me.scopes()
    assert gateway.count("GET", "/api/me/scopes") == 1


def test_a_post_without_an_idempotency_key_is_sent_once(gateway: MockGateway):
    gateway.route("POST", "/api/documents/ingest", status=503, json_body={"error": "down"})
    with eventium.Eventium(
        api_key="evk_x",
        base_url="https://api.eventium.test",
        transport=gateway.transport(),
        retry=_fast_policy(),
    ) as client:
        with pytest.raises(eventium.ServiceUnavailableError):
            client.documents.ingest(content="hello")
    assert gateway.count("POST", "/api/documents/ingest") == 1


def test_a_post_with_an_idempotency_key_is_retried(gateway: MockGateway):
    gateway.route_sequence(
        "POST",
        "/api/media/uploads/init",
        [(503, {"error": "down"}), (200, {"upload_id": "u1"})],
    )
    with eventium.Eventium(
        api_key="evk_x",
        base_url="https://api.eventium.test",
        transport=gateway.transport(),
        retry=_fast_policy(),
    ) as client:
        client.media.init_upload({"filename": "a.png"}, idempotency_key="once-only")
    assert gateway.count("POST", "/api/media/uploads/init") == 2
    assert gateway.last.headers["idempotency-key"] == "once-only"


def test_rate_limit_retry_uses_the_servers_retry_after(gateway: MockGateway):
    gateway.route_sequence(
        "GET",
        "/api/webhooks/deliveries",
        [(429, canonical_error("RATE_LIMITED", "slow", retryable=True)), (200, {"deliveries": []})],
        headers_per_response=[{"Retry-After": "0.005"}, {}],
    )
    with eventium.Eventium(
        api_key="evk_x",
        base_url="https://api.eventium.test",
        transport=gateway.transport(),
        retry=_fast_policy(),
    ) as client:
        assert client.webhooks.deliveries() == []
    assert gateway.count("GET", "/api/webhooks/deliveries") == 2


def test_connection_errors_are_retried_for_a_safe_method():
    attempts = {"n": 0}

    def flaky(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise httpx.ConnectError("transient")
        return httpx.Response(200, json={"status": "ok"})

    with eventium.Eventium(
        api_key="evk_x",
        base_url="https://api.eventium.test",
        transport=httpx.MockTransport(flaky),
        retry=_fast_policy(),
    ) as client:
        assert client.health.check().healthy is True
    assert attempts["n"] == 3


def test_timeouts_are_retried_then_surface_as_a_timeout_error():
    attempts = {"n": 0}

    def always_timeout(_request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        raise httpx.ReadTimeout("slow")

    with eventium.Eventium(
        api_key="evk_x",
        base_url="https://api.eventium.test",
        transport=httpx.MockTransport(always_timeout),
        retry=_fast_policy(max_retries=2),
    ) as client:
        with pytest.raises(eventium.APITimeoutError):
            client.health.check()
    assert attempts["n"] == 3


async def test_async_retries_match_the_sync_policy(gateway: MockGateway):
    gateway.route_sequence(
        "GET",
        "/api/me/scopes",
        [(502, {"error": "bad gateway"}), (200, {"scopes": []})],
    )
    async with eventium.AsyncEventium(
        api_key="evk_x",
        base_url="https://api.eventium.test",
        transport=gateway.transport(),
        retry=_fast_policy(),
    ) as client:
        await client.me.scopes()
    assert gateway.count("GET", "/api/me/scopes") == 2


async def test_async_post_without_idempotency_is_not_retried(gateway: MockGateway):
    gateway.route("POST", "/api/documents/ingest", status=502, json_body={"error": "bad"})
    async with eventium.AsyncEventium(
        api_key="evk_x",
        base_url="https://api.eventium.test",
        transport=gateway.transport(),
        retry=_fast_policy(),
    ) as client:
        with pytest.raises(eventium.ServerError):
            await client.documents.ingest(content="x")
    assert gateway.count("POST", "/api/documents/ingest") == 1
