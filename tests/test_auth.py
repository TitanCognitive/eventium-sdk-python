"""Credential placement, authentication success and failure."""

from __future__ import annotations

import pytest
from conftest import LIVE_401_BAD_KEY, LIVE_401_NO_CREDENTIAL, MockGateway

import eventium


def test_api_key_is_sent_as_the_x_api_key_header(gateway: MockGateway, client):
    gateway.route("GET", "/api/me/scopes", json_body={"scopes": []})
    client.me.scopes()
    assert gateway.last.headers["x-api-key"] == "evk_test_key_not_a_real_credential"
    assert "authorization" not in gateway.last.headers


def test_a_bearer_token_is_REFUSED_rather_than_sent_as_a_header(gateway: MockGateway):
    """Inverted 2026-11-29: this asserted the header WAS sent.

    It no longer is, deliberately. Measured in production, invalid credentials
    only, so each arm identifies which branch answered:

        no credential   401  "Missing bearer token or API key"
        X-Api-Key only  401  "Invalid API key"
        Bearer only     401  "Bearer compatibility has expired.
                              Exchange it through /api/auth/session."

    and the published contract dropped `BearerAuth` from `securitySchemes`
    altogether. So the header this test used to assert is one the gateway
    refuses whatever its value, and the SDK now refuses it at construction --
    where the mistake actually is -- rather than letting every request 401.

    Kept at this location rather than deleted, so nothing re-adds the old
    behaviour here without a test failing. The positive coverage lives in
    test_bearer_credential_is_retired.py.
    """

    import pytest

    with pytest.raises(eventium.EventiumConfigError) as caught:
        eventium.Eventium(
            bearer_token="jwt-abc",
            base_url="https://api.eventium.test",
            transport=gateway.transport(),
        )
    assert "Bearer compatibility has expired" in str(caught.value)
    # `gateway.last` ASSERTS a request was recorded, so it raises when none
    # was -- which is correct harness design and the wrong instrument here.
    assert gateway.requests == [], (
        "no request may be attempted with a credential the gateway refuses"
    )


def test_no_credential_sends_neither_header(gateway: MockGateway):
    gateway.route("GET", "/api/health", json_body={"status": "ok"})
    with eventium.Eventium(
        base_url="https://api.eventium.test", transport=gateway.transport()
    ) as client:
        client.health.check()
    assert "x-api-key" not in gateway.last.headers
    assert "authorization" not in gateway.last.headers


def test_credential_never_appears_in_the_url(gateway: MockGateway, client):
    gateway.route("GET", "/api/me/scopes", json_body={"scopes": []})
    client.me.scopes()
    assert "evk_test" not in gateway.last.url
    assert gateway.last.query == {}


def test_user_agent_identifies_the_sdk_and_version(gateway: MockGateway, client):
    gateway.route("GET", "/api/health", json_body={"status": "ok"})
    client.health.check()
    agent = gateway.last.headers["user-agent"]
    assert agent.startswith("eventium-python/")
    assert eventium.__version__ in agent


def test_default_headers_are_sent(gateway: MockGateway):
    gateway.route("GET", "/api/health", json_body={"status": "ok"})
    with eventium.Eventium(
        base_url="https://api.eventium.test",
        transport=gateway.transport(),
        default_headers={"X-Tenant": "acme"},
    ) as client:
        client.health.check()
    assert gateway.last.headers["x-tenant"] == "acme"


def test_request_id_is_forwarded_for_correlation(gateway: MockGateway, client):
    gateway.route("POST", "/api/chat/threads", status=201, json_body={"id": "t1"})
    client.chat.threads.create(
        client_thread_id="0b1d1b2a-0000-4000-8000-000000000001"
    )
    assert "x-request-id" not in gateway.last.headers

    gateway.route("POST", "/api/documents/ingest", status=202, json_body={"job_id": "j1"})
    client.request(
        "POST", "/api/documents/ingest", json_body={"content": "x"}, request_id="corr-9"
    )
    assert gateway.last.headers["x-request-id"] == "corr-9"


# -- failure paths -----------------------------------------------------


def test_invalid_key_raises_authentication_error(gateway: MockGateway, client):
    gateway.route("GET", "/api/me/scopes", status=401, json_body=LIVE_401_BAD_KEY)
    with pytest.raises(eventium.AuthenticationError):
        client.me.scopes()


def test_verify_credential_returns_false_only_for_a_401(gateway: MockGateway, client):
    gateway.route("GET", "/api/me/scopes", status=401, json_body=LIVE_401_BAD_KEY)
    assert client.verify_credential() is False


def test_verify_credential_returns_true_on_success(gateway: MockGateway, client):
    gateway.route("GET", "/api/me/scopes", json_body={"scopes": []})
    assert client.verify_credential() is True


def test_verify_credential_raises_rather_than_conflating_an_outage(
    gateway: MockGateway, client
):
    # A 503 must not read as "your key is wrong": that is how a service ends
    # up telling a user to rotate a credential that was fine.
    gateway.route("GET", "/api/me/scopes", status=503, json_body={"error": "down"})
    with pytest.raises(eventium.ServiceUnavailableError):
        client.verify_credential()


def test_verify_credential_without_a_credential_is_a_config_error(gateway: MockGateway):
    with eventium.Eventium(
        base_url="https://api.eventium.test", transport=gateway.transport()
    ) as client:
        with pytest.raises(eventium.EventiumConfigError, match="EVENTIUM_API_KEY"):
            client.verify_credential()


def test_insufficient_scope_is_a_permission_error_with_the_capability(
    gateway: MockGateway, client
):
    from conftest import canonical_error

    gateway.route(
        "GET",
        "/api/webhooks/endpoints",
        status=403,
        json_body=canonical_error(
            "SCOPE_NOT_PERMITTED", "key scope too narrow", capability="webhook_manage"
        ),
    )
    with pytest.raises(eventium.PermissionDeniedError) as caught:
        client.webhooks.endpoints.list()
    assert caught.value.capability == "webhook_manage"


def test_unauthorized_project_access_is_not_flattened_to_not_found(
    gateway: MockGateway, client
):
    # 404 from /api/me/capabilities means "unknown or unowned scope"; the SDK
    # must surface the status the server chose, not reinterpret it.
    gateway.route("GET", "/api/me/capabilities", status=404, json_body={"error": "unknown scope"})
    with pytest.raises(eventium.NotFoundError):
        client.me.capabilities(workspace_id="0b1d1b2a-0000-4000-8000-000000000009")


def test_missing_credential_dialect_on_a_public_client(gateway: MockGateway):
    gateway.route("GET", "/api/chat/threads", status=401, json_body=LIVE_401_NO_CREDENTIAL)
    with eventium.Eventium(
        base_url="https://api.eventium.test", transport=gateway.transport()
    ) as client:
        with pytest.raises(eventium.AuthenticationError) as caught:
            client.chat.threads.list()
    assert "Missing bearer token or API key" in caught.value.message


async def test_async_client_sends_the_same_credential_header(gateway: MockGateway):
    gateway.route("GET", "/api/me/scopes", json_body={"scopes": []})
    async with eventium.AsyncEventium(
        api_key="evk_async",
        base_url="https://api.eventium.test",
        transport=gateway.transport(),
    ) as client:
        await client.me.scopes()
    assert gateway.last.headers["x-api-key"] == "evk_async"


async def test_async_verify_credential(gateway: MockGateway):
    gateway.route("GET", "/api/me/scopes", status=401, json_body=LIVE_401_BAD_KEY)
    async with eventium.AsyncEventium(
        api_key="evk_async",
        base_url="https://api.eventium.test",
        transport=gateway.transport(),
    ) as client:
        assert await client.verify_credential() is False
