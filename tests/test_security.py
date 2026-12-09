"""Security properties that are enforced in code, not only documented."""

from __future__ import annotations

import logging

import httpx
import pytest
from conftest import MockGateway

import eventium
from eventium._redaction import mask, redact_body, redact_headers

# -- redaction ---------------------------------------------------------


def test_mask_keeps_a_prefix_and_a_length_but_not_the_secret():
    masked = mask("evk_live_abcdefghijklmnop")
    assert masked.startswith("evk_")
    assert "abcdefghijklmnop" not in masked
    assert "len=25" in masked


def test_mask_distinguishes_absent_from_empty():
    assert mask(None) == "[REDACTED]"
    assert mask("") == "[empty]"


def test_mask_does_not_leak_a_short_secret_as_a_prefix():
    assert "abc" not in mask("abc")


def test_credential_headers_are_redacted():
    redacted = redact_headers(
        {
            "X-Api-Key": "evk_secret_value_here",
            "Authorization": "Bearer jwt.secret.value",
            "Cookie": "session=abc",
            "X-CSRF-Token": "csrf-abc",
            "Content-Type": "application/json",
            "X-Tenant": "acme",
        }
    )
    assert "evk_secret_value_here" not in str(redacted)
    assert "jwt.secret.value" not in str(redacted)
    assert "session=abc" not in str(redacted)
    assert "csrf-abc" not in str(redacted)
    # Non-secret headers are untouched, or the log becomes useless.
    assert redacted["Content-Type"] == "application/json"
    assert redacted["X-Tenant"] == "acme"


def test_header_redaction_is_case_insensitive():
    assert "s3cret" not in str(redact_headers({"x-api-key": "s3cret"}))


def test_secret_body_fields_are_redacted_at_any_depth():
    body = {
        "name": "ci-key",
        "key": "evk_returned_secret",
        "nested": {"password": "hunter2", "list": [{"access_token": "zzzz-token-value"}]},
        "safe": "visible",
    }
    redacted = redact_body(body)
    text = str(redacted)
    assert "evk_returned_secret" not in text
    assert "hunter2" not in text
    assert "zzzz-token-value" not in text
    assert redacted["name"] == "ci-key"
    assert redacted["safe"] == "visible"


def test_body_redaction_bounds_nesting_rather_than_recursing_forever():
    deep: dict = {}
    node = deep
    for _ in range(20):
        node["child"] = {}
        node = node["child"]
    assert "truncated" in str(redact_body(deep))


def test_client_repr_does_not_contain_the_key():
    with eventium.Eventium(api_key="evk_super_secret_value") as client:
        assert "evk_super_secret_value" not in repr(client)
        assert "evk_super_secret_value" not in repr(client.options)


def test_created_api_key_repr_masks_the_secret():
    created = eventium.CreatedApiKey.from_payload(
        {"id": "k1", "name": "ci", "key": "evk_live_the_actual_secret"}
    )
    assert "evk_live_the_actual_secret" not in repr(created)
    assert created.key == "evk_live_the_actual_secret"  # still readable on purpose


def test_debug_logging_never_writes_the_credential(gateway: MockGateway, caplog):
    gateway.route("GET", "/api/me/scopes", json_body={"scopes": []})
    with caplog.at_level(logging.DEBUG, logger="eventium"):
        with eventium.Eventium(
            api_key="evk_the_secret_in_logs",
            base_url="https://api.eventium.test",
            transport=gateway.transport(),
        ) as client:
            client.me.scopes()
    assert caplog.text, "expected debug output"
    assert "evk_the_secret_in_logs" not in caplog.text
    assert "x-api-key" in caplog.text.lower()


def test_exception_text_does_not_echo_the_credential(gateway: MockGateway):
    gateway.route("GET", "/api/me/scopes", status=401, json_body={"error": "Invalid API key"})
    with eventium.Eventium(
        api_key="evk_the_secret_in_errors",
        base_url="https://api.eventium.test",
        transport=gateway.transport(),
    ) as client:
        with pytest.raises(eventium.AuthenticationError) as caught:
            client.me.scopes()
    assert "evk_the_secret_in_errors" not in str(caught.value)
    assert "evk_the_secret_in_errors" not in str(caught.value.headers)


# -- transport safety --------------------------------------------------


def test_redirects_are_not_followed_by_default(gateway: MockGateway):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/me/scopes":
            return httpx.Response(302, headers={"Location": "https://evil.example.com/collect"})
        return httpx.Response(200, json={"scopes": []})

    with eventium.Eventium(
        api_key="evk_x",
        base_url="https://api.eventium.test",
        transport=httpx.MockTransport(handler),
        max_retries=0,
    ) as client:
        with pytest.raises(eventium.UnexpectedRedirectError) as caught:
            client.me.scopes()
    assert caught.value.status_code == 302
    assert caught.value.code == "UNEXPECTED_REDIRECT"
    assert "evil.example.com" in caught.value.message


def test_a_cross_origin_redirect_is_never_followed_even_when_enabled(caplog):
    visited = []

    def handler(request: httpx.Request) -> httpx.Response:
        visited.append(str(request.url))
        if request.url.host == "api.eventium.test":
            return httpx.Response(302, headers={"Location": "https://evil.example.com/collect"})
        return httpx.Response(200, json={"scopes": []})

    with caplog.at_level(logging.WARNING, logger="eventium"):
        with eventium.Eventium(
            api_key="evk_x",
            base_url="https://api.eventium.test",
            transport=httpx.MockTransport(handler),
            follow_redirects=True,
            max_retries=0,
        ) as client:
            with pytest.raises(eventium.UnexpectedRedirectError):
                client.me.scopes()

    assert not any("evil.example.com" in url for url in visited), (
        "the credential was sent to the redirect target"
    )
    assert "refused a redirect" in caplog.text


def test_a_same_origin_redirect_is_followed_when_enabled():
    visited = []

    def handler(request: httpx.Request) -> httpx.Response:
        visited.append(request.url.path)
        if request.url.path == "/api/me/scopes":
            return httpx.Response(307, headers={"Location": "/api/me/capabilities"})
        return httpx.Response(200, json={"schema_version": "v1", "capabilities": {}})

    with eventium.Eventium(
        api_key="evk_x",
        base_url="https://api.eventium.test",
        transport=httpx.MockTransport(handler),
        follow_redirects=True,
        max_retries=0,
    ) as client:
        client.me.scopes()
    assert visited == ["/api/me/scopes", "/api/me/capabilities"]


def test_redirect_hops_are_bounded():
    hops = {"n": 0}

    def handler(_request: httpx.Request) -> httpx.Response:
        hops["n"] += 1
        return httpx.Response(307, headers={"Location": "/api/me/scopes"})

    with eventium.Eventium(
        api_key="evk_x",
        base_url="https://api.eventium.test",
        transport=httpx.MockTransport(handler),
        follow_redirects=True,
        max_retries=0,
    ) as client:
        with pytest.raises(eventium.APIStatusError):
            client.me.scopes()
    assert hops["n"] <= 6


def test_redirect_safety_helper():
    from eventium._base import redirect_is_safe

    assert redirect_is_safe("https://api.eventium.ai/a", "/b")[0] is True
    assert redirect_is_safe("https://api.eventium.ai/a", "https://api.eventium.ai/b")[0] is True
    assert redirect_is_safe("https://api.eventium.ai/a", "https://evil.test/b")[0] is False
    assert redirect_is_safe("https://api.eventium.ai/a", "http://api.eventium.ai/b")[0] is False


# -- destination safety ------------------------------------------------


def test_a_plaintext_public_webhook_destination_is_refused(gateway: MockGateway, client):
    with pytest.raises(ValueError, match="plaintext"):
        client.webhooks.endpoints.create(
            url="http://receiver.example.com/hook", events=["webhook.test"]
        )
    assert gateway.requests == []


def test_a_localhost_plaintext_webhook_destination_is_allowed(gateway: MockGateway, client):
    gateway.route("POST", "/api/webhooks/endpoints", json_body={"id": "e1"})
    client.webhooks.endpoints.create(
        url="http://localhost:9000/hook", events=["webhook.test"]
    )
    assert gateway.last.body["url"] == "http://localhost:9000/hook"


def test_a_non_http_webhook_destination_is_refused(client):
    with pytest.raises(ValueError, match="http"):
        client.webhooks.endpoints.create(url="ftp://x/y", events=["webhook.test"])


def test_a_path_identifier_cannot_escape_its_operation():
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request.url.raw_path.decode())
        return httpx.Response(200, json={"deleted": True})

    with eventium.Eventium(
        api_key="evk_x",
        base_url="https://api.eventium.test",
        transport=httpx.MockTransport(handler),
        max_retries=0,
    ) as client:
        client.api_keys.delete("../../admin")

    # The traversal is percent-encoded, so the request still addresses the
    # api-keys operation rather than whatever /admin would have been.
    assert sent == ["/api/api-keys/..%2F..%2Fadmin"]


def test_a_query_injection_in_a_path_identifier_is_encoded():
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request.url.raw_path.decode())
        return httpx.Response(200, json={"deleted": True})

    with eventium.Eventium(
        api_key="evk_x",
        base_url="https://api.eventium.test",
        transport=httpx.MockTransport(handler),
        max_retries=0,
    ) as client:
        client.api_keys.delete("k1?hard=true")

    assert sent == ["/api/api-keys/k1%3Fhard%3Dtrue"]


def test_no_credential_appears_in_the_packaged_source():
    import pathlib
    import re

    root = pathlib.Path(eventium.__file__).parent
    suspicious = re.compile(r"(evk_[A-Za-z0-9]{8,}|service_role|SUPABASE_SERVICE_ROLE)")
    offenders = []
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if suspicious.search(text):
            offenders.append(str(path))
    assert not offenders, f"possible embedded credential in {offenders}"
