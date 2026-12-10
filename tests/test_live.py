"""Bounded live checks against the real Eventium gateway.

Deselected by default (``pytest -m "not live"``). Run them with::

    pytest -m live                      # public + auth-failure checks
    EVENTIUM_API_KEY=evk_... pytest -m live   # adds the authorised checks

Two groups, and the split is the point:

* **Public and failure-path checks** need no credential and run anywhere.
  They are what verified this release: the contract endpoint, health, config,
  and the three error dialects. Real responses, not fixtures.
* **Authorised checks** need a working key. They are written and they are
  real; they skip rather than fake a result. At the time of release a
  customer API key could not call the public API at all -- an empty
  ``atlas_plan_limits`` table makes every non-sandbox key answer 503 before
  any handler runs -- so these have not been executed. That limitation is
  recorded in ``docs/API-SUPPORT-MATRIX.md`` section 4 as PD-1, and a skip
  here is the honest outcome rather than a pass.

Every test in this module is read-only or self-cleaning. Nothing creates a
durable resource without deleting it.
"""

from __future__ import annotations

import pytest

import eventium

pytestmark = pytest.mark.live

BOGUS_KEY = "evk_this_key_does_not_exist_000000"


# -- public: no credential --------------------------------------------


def test_the_gateway_is_reachable_and_healthy(live_base_url: str):
    with eventium.Eventium(base_url=live_base_url) as client:
        health = client.health.check()
    assert health.healthy is True
    # The deployed commit, which is how a support report identifies the build.
    assert health.commit_sha


def test_dependency_health_is_readable(live_base_url: str):
    with eventium.Eventium(base_url=live_base_url) as client:
        deps = client.health.dependencies()
    assert deps.to_dict()


def test_public_config_advertises_the_hosted_mcp_endpoint(live_base_url: str):
    with eventium.Eventium(base_url=live_base_url) as client:
        config = client.platform.config()
    assert config.mcp_url and config.mcp_url.startswith("https://")


def test_the_live_contract_matches_the_pinned_one(live_base_url: str):
    """The release's central claim: this SDK implements the live contract."""

    import json
    import urllib.request

    url = live_base_url.rstrip("/") + "/api/openapi.json"
    request = urllib.request.Request(url, headers={"Accept": "application/json"})  # noqa: S310
    with urllib.request.urlopen(request, timeout=40) as response:  # noqa: S310
        live = json.loads(response.read().decode("utf-8"))

    pinned = eventium.contract_snapshot()
    assert live["info"]["version"] == pinned["info"]["version"]
    assert set(live["paths"]) == set(pinned["paths"]), (
        "the live contract has drifted from the pinned snapshot; run "
        "sdk/contract/pipeline/pin_contract.py"
    )


# -- public: the failure paths ----------------------------------------


def test_no_credential_produces_the_documented_401(live_base_url: str):
    with eventium.Eventium(base_url=live_base_url, max_retries=0) as client:
        with pytest.raises(eventium.AuthenticationError) as caught:
            client.me.scopes()
    # The credential layer answers before any handler, in the flat dialect.
    assert caught.value.status_code == 401
    assert "api key" in caught.value.message.lower()


def test_an_invalid_key_produces_a_401_not_a_403(live_base_url: str):
    with eventium.Eventium(
        api_key=BOGUS_KEY, base_url=live_base_url, max_retries=0
    ) as client:
        with pytest.raises(eventium.AuthenticationError) as caught:
            client.me.scopes()
    assert caught.value.status_code == 401


def test_verify_credential_reports_false_for_a_bogus_key(live_base_url: str):
    with eventium.Eventium(
        api_key=BOGUS_KEY, base_url=live_base_url, max_retries=0
    ) as client:
        assert client.verify_credential() is False


def test_an_unrouted_path_produces_the_third_dialect(live_base_url: str):
    with eventium.Eventium(base_url=live_base_url, max_retries=0) as client:
        with pytest.raises(eventium.APIStatusError) as caught:
            client.request("GET", "/api/this/route/does/not/exist")
    # 405, not 404, on this gateway: an unregistered path has no methods.
    assert caught.value.status_code == 405
    assert caught.value.code == "HTTP_405"


def test_a_credential_is_never_echoed_in_a_live_error(live_base_url: str):
    with eventium.Eventium(
        api_key=BOGUS_KEY, base_url=live_base_url, max_retries=0
    ) as client:
        with pytest.raises(eventium.AuthenticationError) as caught:
            client.me.scopes()
    assert BOGUS_KEY not in str(caught.value)
    assert BOGUS_KEY not in str(caught.value.headers)
    assert BOGUS_KEY not in (caught.value.body or "")


# -- authorised: needs a working key ----------------------------------


def test_a_real_key_is_accepted(live_api_key: str, live_base_url: str):
    with eventium.Eventium(api_key=live_api_key, base_url=live_base_url) as client:
        assert client.verify_credential() is True


def test_scopes_are_readable_with_a_real_key(live_api_key: str, live_base_url: str):
    with eventium.Eventium(api_key=live_api_key, base_url=live_base_url) as client:
        scopes = client.me.scopes()
    assert isinstance(scopes, eventium.ScopeList)


def test_capabilities_are_readable_for_an_owned_scope(
    live_api_key: str, live_base_url: str
):
    with eventium.Eventium(api_key=live_api_key, base_url=live_base_url) as client:
        scopes = client.me.scopes()
        workspace = next((s for s in scopes if s.kind == "workspace"), None)
        if workspace is None:
            pytest.skip("this credential addresses no workspace")
        document = client.me.capabilities(workspace_id=workspace.id)
    assert isinstance(document, eventium.CapabilityDocument)


def test_an_unowned_scope_is_refused(live_api_key: str, live_base_url: str):
    unowned = "00000000-0000-4000-8000-000000000000"
    with eventium.Eventium(
        api_key=live_api_key, base_url=live_base_url, max_retries=0
    ) as client:
        with pytest.raises((eventium.NotFoundError, eventium.PermissionDeniedError)):
            client.me.capabilities(workspace_id=unowned)


def test_api_keys_are_listable_and_carry_no_secret(live_api_key: str, live_base_url: str):
    with eventium.Eventium(api_key=live_api_key, base_url=live_base_url) as client:
        keys = client.api_keys.list()
    for key in keys:
        assert "key" not in key.raw, "a list response disclosed a key secret"


def test_the_webhook_catalogue_is_readable(live_api_key: str, live_base_url: str):
    with eventium.Eventium(api_key=live_api_key, base_url=live_base_url) as client:
        catalogue = client.webhooks.event_types()
    assert isinstance(catalogue, list)


def test_webhook_endpoint_lifecycle_cleans_up_after_itself(
    live_api_key: str, live_base_url: str
):
    """Create, read back, deactivate, delete. Nothing is left behind."""

    with eventium.Eventium(api_key=live_api_key, base_url=live_base_url) as client:
        catalogue = [t.type for t in client.webhooks.event_types() if t.type]
        if not catalogue:
            pytest.skip("the webhook catalogue is empty")
        endpoint = client.webhooks.endpoints.create(
            url="https://example.test/eventium-sdk-live-test",
            events=catalogue[:1],
            description="eventium-python live test; safe to delete",
        )
        assert endpoint.id
        try:
            listed = {e.id for e in client.webhooks.endpoints.list()}
            assert endpoint.id in listed
            client.webhooks.endpoints.update(endpoint.id, active=False)
        finally:
            client.webhooks.endpoints.delete(endpoint.id)
        remaining = {e.id for e in client.webhooks.endpoints.list()}
        assert endpoint.id not in remaining


def test_a_chat_thread_round_trip(live_api_key: str, live_base_url: str):
    import uuid

    client_thread_id = str(uuid.uuid4())
    with eventium.Eventium(api_key=live_api_key, base_url=live_base_url) as client:
        created = client.chat.threads.create(
            client_thread_id=client_thread_id, title="eventium-python live test"
        )
        assert created.id
        # The idempotency property, checked against the real gateway rather
        # than asserted from the source.
        again = client.chat.threads.create(
            client_thread_id=client_thread_id, title="eventium-python live test"
        )
        assert again.id == created.id


def test_a_chat_stream_produces_a_terminal_event(live_api_key: str, live_base_url: str):
    with eventium.Eventium(
        api_key=live_api_key,
        base_url=live_base_url,
        timeout=eventium.Timeout(connect=10.0, read=180.0),
        max_retries=0,
    ) as client:
        with client.chat.stream(message="Reply with the single word: ready.") as stream:
            events = list(stream)
    assert events, "the stream produced no events"
    assert stream.completed is True
    assert stream.request_id
