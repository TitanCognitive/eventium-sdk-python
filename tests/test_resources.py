"""Request serialisation and response parsing, one test per operation.

Every wrapped operation appears here. The assertions are on the wire: the
method, the path, the query, and the exact JSON body sent. A model that reads
a response correctly but sends the wrong body is the failure a round-trip
test through a hand-written mock would miss.
"""

from __future__ import annotations

import pytest
from conftest import MockGateway

import eventium

WORKSPACE = "0b1d1b2a-0000-4000-8000-000000000001"
PROJECT = "0b1d1b2a-0000-4000-8000-000000000002"
THREAD_CLIENT_ID = "0b1d1b2a-0000-4000-8000-000000000003"


# -- health and platform -----------------------------------------------


def test_health_check(gateway: MockGateway, client):
    gateway.route("GET", "/api/health", json_body={"status": "ok", "commit_sha": "abc123"})
    health = client.health.check()
    assert (gateway.last.method, gateway.last.path) == ("GET", "/api/health")
    assert health.healthy is True
    assert health.commit_sha == "abc123"
    assert health.to_dict()["status"] == "ok"


@pytest.mark.parametrize(
    "payload,expected",
    [
        ({"status": "ok"}, True),
        ({"status": "healthy"}, True),
        ({"ok": True}, True),
        ({"status": "degraded"}, False),
        ({"ok": False}, False),
        ({}, False),
    ],
)
def test_health_predicate_accepts_both_shapes_and_nothing_else(
    gateway: MockGateway, client, payload, expected
):
    gateway.route("GET", "/api/health", json_body=payload)
    assert client.health.check().healthy is expected


def test_health_dependencies(gateway: MockGateway, client):
    gateway.route(
        "GET", "/api/health/deps", json_body={"supabase": "ok", "atlas": "degraded"}
    )
    deps = client.health.dependencies()
    assert gateway.last.path == "/api/health/deps"
    assert deps.get("atlas") == "degraded"


def test_platform_config(gateway: MockGateway, client):
    gateway.route(
        "GET",
        "/api/public-config",
        json_body={
            "mcp_url": "https://mcp.eventium.ai/mcp",
            "mcp_hub_url": "https://mcp.eventium.ai/mcp-hub",
            "feature_flags": {"mcp_enabled": True},
        },
    )
    config = client.platform.config()
    assert config.mcp_url == "https://mcp.eventium.ai/mcp"

    # `feature_flags` has NO typed accessor, deliberately -- removed before
    # first publication because eight of the nine flags the server advertises
    # gate nothing, and a published accessor makes every key a contract.
    #
    # This asserts BOTH halves, because either alone would be satisfied by a
    # mistake: the data must STILL BE REACHABLE (so the removal did not drop
    # it), and the typed attribute must be GONE (so nobody restores it as a
    # convenience without reading why it went).
    assert config["feature_flags"] == {"mcp_enabled": True}
    assert config.raw["feature_flags"] == {"mcp_enabled": True}
    assert not hasattr(config, "feature_flags")


# -- identity ----------------------------------------------------------


def test_me_scopes(gateway: MockGateway, client):
    gateway.route(
        "GET",
        "/api/me/scopes",
        json_body={
            "scopes": [
                {"id": WORKSPACE, "kind": "workspace", "name": "Orion Test"},
                {"id": PROJECT, "kind": "project", "name": "Helios"},
            ]
        },
    )
    scopes = client.me.scopes()
    assert len(scopes) == 2
    assert [s.kind for s in scopes] == ["workspace", "project"]
    assert scopes.items[1].name == "Helios"


def test_me_scopes_accepts_an_items_key(gateway: MockGateway, client):
    gateway.route("GET", "/api/me/scopes", json_body={"items": [{"id": "s1"}]})
    assert len(client.me.scopes()) == 1


def test_me_capabilities_without_a_workspace(gateway: MockGateway, client):
    gateway.route(
        "GET",
        "/api/me/capabilities",
        json_body={"schema_version": "capability.v1", "capabilities": {"apex_workspace": True}},
    )
    caps = client.me.capabilities()
    assert gateway.last.query == {}
    assert caps.allows("apex_workspace") is True
    assert caps.allows("runtime_admin") is False


def test_me_capabilities_with_a_workspace(gateway: MockGateway, client):
    gateway.route("GET", "/api/me/capabilities", json_body={"capabilities": {}})
    client.me.capabilities(workspace_id=WORKSPACE)
    assert gateway.last.query == {"workspace_id": WORKSPACE}


def test_capability_object_form_is_understood(gateway: MockGateway, client):
    gateway.route(
        "GET",
        "/api/me/capabilities",
        json_body={"capabilities": {"chat": {"granted": False}, "forge": {"granted": True}}},
    )
    caps = client.me.capabilities()
    assert caps.allows("chat") is False
    assert caps.allows("forge") is True


# -- api keys ----------------------------------------------------------


def test_api_keys_list(gateway: MockGateway, client):
    # SDK-DEFECT-01. The contract declares this response as {"keys": [...]},
    # and this fixture previously said {"items": [...]} -- a shape the
    # operation does not return. The test passed, the SDK returned [] against
    # the real gateway, and the fixture was the thing hiding it. Fixtures for
    # a documented response now use the documented key.
    gateway.route(
        "GET",
        "/api/api-keys",
        json_body={
            "keys": [
                {
                    "id": "k1",
                    "name": "ci",
                    "active": True,
                    "created_at": "2026-11-01T00:00:00Z",
                    "scopes": ["chat:read"],
                },
                {
                    "id": "k2",
                    "name": "prod",
                    "active": False,
                    "created_at": "2026-11-02T00:00:00Z",
                    "scopes": [],
                },
            ]
        },
    )
    keys = client.api_keys.list()
    # The count is the assertion that fails on the defect: the old code read
    # no collection at all and returned an empty list, not a wrong one.
    assert len(keys) == 2
    assert [k.id for k in keys] == ["k1", "k2"]
    assert keys[0].name == "ci"
    assert keys[0].scopes == ["chat:read"]
    # Metadata only: the list response must never carry a secret.
    assert "key" not in keys[0].raw


def test_api_keys_list_still_accepts_the_generic_collection_key(
    gateway: MockGateway, client
):
    # Appending "keys" must not cost us tolerance of a gateway that answers
    # with the generic shape instead.
    gateway.route(
        "GET", "/api/api-keys", json_body={"items": [{"id": "k1", "name": "ci"}]}
    )
    assert [k.id for k in client.api_keys.list()] == ["k1"]


def test_api_keys_list_of_nothing_is_an_empty_list(gateway: MockGateway, client):
    gateway.route("GET", "/api/api-keys", json_body={"keys": []})
    assert client.api_keys.list() == []


def test_api_keys_create(gateway: MockGateway, client):
    gateway.route(
        "POST", "/api/api-keys", json_body={"id": "k2", "name": "ci", "key": "evk_new"}
    )
    created = client.api_keys.create(name="ci", scopes=["chat:read", "chat:write"])
    assert gateway.last.method == "POST"
    assert gateway.last.body == {"name": "ci", "scopes": ["chat:read", "chat:write"]}
    assert created.key == "evk_new"


def test_api_keys_create_without_scopes_omits_the_field(gateway: MockGateway, client):
    gateway.route("POST", "/api/api-keys", json_body={"key": "evk_new"})
    client.api_keys.create(name="ci")
    assert gateway.last.body == {"name": "ci"}


def test_api_keys_create_rejects_an_empty_name(client):
    with pytest.raises(ValueError, match="name"):
        client.api_keys.create(name="  ")


def test_api_keys_create_rejects_a_string_where_a_scope_list_belongs(client):
    with pytest.raises(ValueError, match="list of strings"):
        client.api_keys.create(name="ci", scopes="chat:read")


def test_api_keys_delete(gateway: MockGateway, client):
    gateway.route(
        "DELETE",
        "/api/api-keys/k1",
        json_body={"deleted": True},
        contract_path="/api/api-keys/{key_id}",
    )
    client.api_keys.delete("k1")
    assert (gateway.last.method, gateway.last.path) == ("DELETE", "/api/api-keys/k1")


def test_api_keys_delete_rejects_an_empty_id(client):
    with pytest.raises(ValueError, match="key_id"):
        client.api_keys.delete("")


# -- webhooks ----------------------------------------------------------


def test_webhook_event_types(gateway: MockGateway, client):
    gateway.route(
        "GET",
        "/api/webhooks/events",
        json_body={"events": [{"type": "chat.completed", "description": "a turn finished"}]},
    )
    types = client.webhooks.event_types()
    assert types[0].type == "chat.completed"


def test_webhook_event_types_accepts_a_list_of_strings(gateway: MockGateway, client):
    gateway.route("GET", "/api/webhooks/events", json_body={"events": ["chat.completed"]})
    assert client.webhooks.event_types()[0].type == "chat.completed"


def test_webhook_endpoints_list(gateway: MockGateway, client):
    gateway.route(
        "GET",
        "/api/webhooks/endpoints",
        json_body={
            "endpoints": [
                {"id": "e1", "url": "https://r.example.com/h", "events": ["chat.completed"],
                 "active": True}
            ]
        },
    )
    endpoints = client.webhooks.endpoints.list()
    assert endpoints[0].url == "https://r.example.com/h"
    assert endpoints[0].events == ["chat.completed"]


def test_webhook_endpoint_create(gateway: MockGateway, client):
    gateway.route("POST", "/api/webhooks/endpoints", json_body={"id": "e1"})
    client.webhooks.endpoints.create(
        url="https://r.example.com/h", events=["chat.completed"], description="prod"
    )
    assert gateway.last.body == {
        "url": "https://r.example.com/h",
        "events": ["chat.completed"],
        "description": "prod",
    }


def test_webhook_endpoint_create_requires_at_least_one_event(client):
    with pytest.raises(ValueError, match="at least one event"):
        client.webhooks.endpoints.create(url="https://r.example.com/h", events=[])


def test_webhook_endpoint_update(gateway: MockGateway, client):
    gateway.route(
        "PATCH",
        "/api/webhooks/endpoints/e1",
        json_body={"id": "e1", "active": False},
        contract_path="/api/webhooks/endpoints/{endpoint_id}",
    )
    client.webhooks.endpoints.update("e1", active=False)
    assert gateway.last.method == "PATCH"
    assert gateway.last.body == {"active": False}


def test_webhook_endpoint_update_refuses_an_empty_patch(client):
    with pytest.raises(ValueError, match="at least one"):
        client.webhooks.endpoints.update("e1")


def test_webhook_endpoint_delete_is_soft_by_default(gateway: MockGateway, client):
    gateway.route(
        "DELETE",
        "/api/webhooks/endpoints/e1",
        json_body={"deleted": True},
        contract_path="/api/webhooks/endpoints/{endpoint_id}",
    )
    client.webhooks.endpoints.delete("e1")
    assert gateway.last.query == {}


def test_webhook_endpoint_delete_hard_sends_the_flag(gateway: MockGateway, client):
    gateway.route(
        "DELETE",
        "/api/webhooks/endpoints/e1",
        json_body={"deleted": True},
        contract_path="/api/webhooks/endpoints/{endpoint_id}",
    )
    client.webhooks.endpoints.delete("e1", hard=True)
    assert gateway.last.query == {"hard": "true"}


def test_webhook_deliveries_with_a_limit(gateway: MockGateway, client):
    gateway.route(
        "GET",
        "/api/webhooks/deliveries",
        json_body={"deliveries": [{"id": "d1", "status": "delivered", "response_status": 200}]},
    )
    deliveries = client.webhooks.deliveries(limit=5)
    assert gateway.last.query == {"limit": "5"}
    assert deliveries[0].response_status == 200


def test_webhook_deliveries_without_a_limit_sends_no_query(gateway: MockGateway, client):
    gateway.route("GET", "/api/webhooks/deliveries", json_body={"deliveries": []})
    client.webhooks.deliveries()
    assert gateway.last.query == {}


def test_webhook_deliveries_rejects_a_zero_limit(client):
    with pytest.raises(ValueError, match="limit"):
        client.webhooks.deliveries(limit=0)


def test_webhook_send_test_defaults_to_the_documented_event(gateway: MockGateway, client):
    gateway.route("POST", "/api/webhooks/test", json_body={"queued": True})
    result = client.webhooks.send_test(data={"hello": "world"})
    assert gateway.last.body == {"event_type": "webhook.test", "data": {"hello": "world"}}
    assert result.queued is True


def test_webhook_send_test_to_one_endpoint(gateway: MockGateway, client):
    gateway.route("POST", "/api/webhooks/test", json_body={"queued": True})
    client.webhooks.send_test(event_type="chat.completed", endpoint_id="e1")
    assert gateway.last.body == {"event_type": "chat.completed", "endpoint_id": "e1"}


# -- chat --------------------------------------------------------------


def test_chat_threads_list(gateway: MockGateway, client):
    gateway.route(
        "GET",
        "/api/chat/threads",
        json_body={"threads": [{"id": "t1", "title": "First", "mode": "single"}]},
    )
    threads = client.chat.threads.list()
    assert len(threads) == 1
    assert threads.items[0].title == "First"


def test_chat_thread_create_pins_the_schema_version(gateway: MockGateway, client):
    gateway.route("POST", "/api/chat/threads", status=201, json_body={"id": "t1"})
    client.chat.threads.create(client_thread_id=THREAD_CLIENT_ID, title="Hello")
    assert gateway.last.body == {
        "schema_version": "1.0",
        "client_thread_id": THREAD_CLIENT_ID,
        "mode": "single",
        "title": "Hello",
    }


def test_chat_thread_create_mints_a_client_thread_id(gateway: MockGateway, client):
    gateway.route("POST", "/api/chat/threads", status=201, json_body={"id": "t1"})
    client.chat.threads.create()
    minted = gateway.last.body["client_thread_id"]
    assert len(minted) == 36 and minted.count("-") == 4


def test_chat_thread_create_scoped_to_a_project(gateway: MockGateway, client):
    gateway.route("POST", "/api/chat/threads", status=201, json_body={"id": "t1"})
    client.chat.threads.create(
        mode="multi",
        client_thread_id=THREAD_CLIENT_ID,
        workspace_id=WORKSPACE,
        project_id=PROJECT,
    )
    assert gateway.last.body["mode"] == "multi"
    assert gateway.last.body["workspace_id"] == WORKSPACE
    assert gateway.last.body["project_id"] == PROJECT


def test_chat_thread_create_rejects_an_unknown_mode(client):
    with pytest.raises(ValueError, match="mode"):
        client.chat.threads.create(mode="duplex")


def test_chat_thread_create_rejects_a_non_uuid_client_thread_id(client):
    with pytest.raises(ValueError, match="client_thread_id"):
        client.chat.threads.create(client_thread_id="thread-1")


def test_resending_the_same_client_thread_id_is_the_idempotency_mechanism(
    gateway: MockGateway, client
):
    gateway.route("POST", "/api/chat/threads", status=201, json_body={"id": "t1"})
    client.chat.threads.create(client_thread_id=THREAD_CLIENT_ID)
    first = gateway.last.body
    client.chat.threads.create(client_thread_id=THREAD_CLIENT_ID)
    assert gateway.last.body == first


# -- mcp, skills, marketplace ------------------------------------------


def test_mcp_tools_list(gateway: MockGateway, client):
    gateway.route(
        "GET",
        "/api/mcp/tools",
        json_body={"tools": [{"name": "atlas.recall", "installed": True}]},
    )
    tools = client.mcp.tools.list()
    assert tools.items[0].name == "atlas.recall"
    assert len(tools) == 1


def test_mcp_tool_install(gateway: MockGateway, client):
    gateway.route("POST", "/api/mcp/tools/install", json_body={"installed": True})
    client.mcp.tools.install(tool="atlas.recall", scope="workspace")
    assert gateway.last.body == {"tool": "atlas.recall", "scope": "workspace"}


def test_mcp_tool_invoke(gateway: MockGateway, client):
    gateway.route("POST", "/api/mcp/tools/invoke", json_body={"result": {"ok": True}})
    result = client.mcp.tools.invoke(tool="atlas.recall", arguments={"q": "helios"})
    assert gateway.last.body == {"tool": "atlas.recall", "arguments": {"q": "helios"}}
    assert result["result"]["ok"] is True


def test_mcp_tool_invoke_requires_a_tool(client):
    with pytest.raises(ValueError, match="tool"):
        client.mcp.tools.invoke(tool="")


def test_skills_list_returns_the_open_object_unchanged(gateway: MockGateway, client):
    gateway.route("GET", "/api/skills", json_body={"skills": [], "meta": {"count": 0}})
    assert client.skills.list() == {"skills": [], "meta": {"count": 0}}


def test_skill_install(gateway: MockGateway, client):
    gateway.route("POST", "/api/skills/install", json_body={"installed": True})
    client.skills.install(skill="summarise", scope="project")
    assert gateway.last.body == {"skill": "summarise", "scope": "project"}


def test_marketplace_listings(gateway: MockGateway, client):
    gateway.route(
        "GET",
        "/api/marketplace/listings",
        json_body={"listings": [{"id": "l1", "name": "Researcher", "version": "1.2.0"}]},
    )
    listings = client.marketplace.list_listings()
    assert listings[0].version == "1.2.0"


def test_marketplace_create_listing_forwards_the_mapping(gateway: MockGateway, client):
    gateway.route("POST", "/api/marketplace/listings", status=201, json_body={"id": "l1"})
    client.marketplace.create_listing({"name": "Researcher", "version": "1.0.0"})
    assert gateway.last.body == {"name": "Researcher", "version": "1.0.0"}


def test_marketplace_create_listing_refuses_an_empty_mapping(client):
    with pytest.raises(ValueError, match="listing"):
        client.marketplace.create_listing({})


def test_marketplace_install(gateway: MockGateway, client):
    gateway.route(
        "POST",
        "/api/marketplace/listings/l1/install",
        json_body={"installed": True},
        contract_path="/api/marketplace/listings/{listing_id}/install",
    )
    client.marketplace.install("l1", options={"scope": "workspace"})
    assert gateway.last.path == "/api/marketplace/listings/l1/install"
    assert gateway.last.body == {"scope": "workspace"}


def test_marketplace_install_surfaces_the_commercial_gate(gateway: MockGateway, client):
    from conftest import canonical_error

    gateway.route(
        "POST",
        "/api/marketplace/listings/l1/install",
        status=403,
        json_body=canonical_error("SUBSCRIPTION_REQUIRED", "a subscription is required"),
        contract_path="/api/marketplace/listings/{listing_id}/install",
    )
    with pytest.raises(eventium.PermissionDeniedError) as caught:
        client.marketplace.install("l1")
    assert caught.value.code == "SUBSCRIPTION_REQUIRED"


# -- documents, media, workspaces --------------------------------------


def test_documents_ingest_content(gateway: MockGateway, client):
    gateway.route(
        "POST", "/api/documents/ingest", status=202, json_body={"job_id": "j1", "status": "queued"}
    )
    receipt = client.documents.ingest(content="Helios launches in March", title="Helios")
    assert gateway.last.body == {"content": "Helios launches in March", "title": "Helios"}
    assert receipt.job_id == "j1"
    assert receipt.status == "queued"


def test_documents_ingest_url(gateway: MockGateway, client):
    gateway.route("POST", "/api/documents/ingest", status=202, json_body={"job_id": "j2"})
    client.documents.ingest(url="https://example.com/a.pdf", project_id=PROJECT)
    assert gateway.last.body == {"url": "https://example.com/a.pdf", "project_id": PROJECT}


def test_documents_ingest_requires_exactly_one_source(client):
    with pytest.raises(ValueError, match="exactly one"):
        client.documents.ingest()
    with pytest.raises(ValueError, match="exactly one"):
        client.documents.ingest(content="a", url="https://example.com")


def test_media_init_upload(gateway: MockGateway, client):
    gateway.route("POST", "/api/media/uploads/init", json_body={"upload_id": "u1"})
    result = client.media.init_upload({"filename": "a.png", "content_type": "image/png"})
    assert gateway.last.body == {"filename": "a.png", "content_type": "image/png"}
    assert result["upload_id"] == "u1"
    assert "idempotency-key" not in gateway.last.headers


def test_media_init_upload_sends_an_idempotency_key(gateway: MockGateway, client):
    gateway.route("POST", "/api/media/uploads/init", json_body={"upload_id": "u1"})
    client.media.init_upload({"filename": "a.png"}, idempotency_key="abc-123")
    assert gateway.last.headers["idempotency-key"] == "abc-123"


def test_workspace_agent_selection(gateway: MockGateway, client):
    gateway.route(
        "POST",
        f"/api/workspaces/{WORKSPACE}/agent-selection",
        json_body={"selected": True},
        contract_path="/api/workspaces/{workspace_id}/agent-selection",
    )
    client.workspaces.select_agent(WORKSPACE, {"agent_id": "a1"})
    assert gateway.last.path == f"/api/workspaces/{WORKSPACE}/agent-selection"
    assert gateway.last.body == {"agent_id": "a1"}


def test_workspace_memory_selection(gateway: MockGateway, client):
    gateway.route(
        "POST",
        f"/api/workspaces/{WORKSPACE}/memory-selection",
        json_body={"selected": True},
        contract_path="/api/workspaces/{workspace_id}/memory-selection",
    )
    client.workspaces.select_memory(WORKSPACE, {"bank_id": "b1"})
    assert gateway.last.body == {"bank_id": "b1"}


def test_workspace_selection_refuses_an_empty_body(client):
    with pytest.raises(ValueError, match="selection"):
        client.workspaces.select_agent(WORKSPACE, {})


# -- forward compatibility ---------------------------------------------


def test_unknown_response_fields_are_preserved(gateway: MockGateway, client):
    gateway.route(
        "GET",
        "/api/chat/threads",
        json_body={
            "threads": [{"id": "t1", "a_field_from_a_future_release": {"nested": 1}}],
            "page_meta": {"total": 1},
        },
    )
    threads = client.chat.threads.list()
    assert threads.items[0].get("a_field_from_a_future_release") == {"nested": 1}
    assert threads.get("page_meta") == {"total": 1}


def test_extra_lets_a_caller_send_a_field_the_sdk_does_not_name(
    gateway: MockGateway, client
):
    gateway.route("POST", "/api/documents/ingest", status=202, json_body={"job_id": "j1"})
    client.documents.ingest(content="x", extra={"future_option": True})
    assert gateway.last.body["future_option"] is True


# -- async spot checks -------------------------------------------------


async def test_async_resources_serialise_identically(gateway: MockGateway):
    gateway.route("POST", "/api/chat/threads", status=201, json_body={"id": "t1"})
    async with eventium.AsyncEventium(
        api_key="evk_x", base_url="https://api.eventium.test", transport=gateway.transport()
    ) as client:
        await client.chat.threads.create(client_thread_id=THREAD_CLIENT_ID, title="Hello")
    assert gateway.last.body == {
        "schema_version": "1.0",
        "client_thread_id": THREAD_CLIENT_ID,
        "mode": "single",
        "title": "Hello",
    }


async def test_async_validation_matches_the_sync_rules(gateway: MockGateway):
    async with eventium.AsyncEventium(
        api_key="evk_x", base_url="https://api.eventium.test", transport=gateway.transport()
    ) as client:
        with pytest.raises(ValueError, match="exactly one"):
            await client.documents.ingest()
        with pytest.raises(ValueError, match="at least one event"):
            await client.webhooks.endpoints.create(url="https://r.test/h", events=[])
