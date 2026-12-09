"""Every published example is executed here, not merely displayed.

An example that has never run is a liability: the `titanvx_sdk` snippet that
used to be published on `developer.eventium.ai/webhooks/` named a package,
a client class and a helper that existed in no repository and on no index, so
nobody who followed it could succeed. These tests exist so that cannot happen
to this SDK's examples.

Each example exposes ``run(client)``. The gateway they run against is the
contract-checked mock, so a path or a body the contract does not describe
fails here.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any, Dict, List

import httpx
import pytest
from conftest import MockGateway

import eventium

EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "docs" / "examples"
EXAMPLE_FILES = sorted(EXAMPLES_DIR.glob("*.py"))


def load(name: str) -> Any:
    path = EXAMPLES_DIR / name
    spec = importlib.util.spec_from_file_location(f"example_{path.stem}", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def ndjson(events: List[Dict[str, Any]]) -> bytes:
    return ("\n".join(json.dumps(e) for e in events) + "\n").encode()


CHAT_EVENTS = [
    {
        "schema_version": "eventium.chat.event.v1",
        "event_id": "e1",
        "request_id": "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
        "sequence": 1,
        "type": "request.accepted",
        "data": {},
        "occurred_at": "2026-11-11T12:00:00Z",
    },
    {
        "schema_version": "eventium.chat.event.v1",
        "event_id": "e2",
        "request_id": "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
        "sequence": 2,
        "type": "atlas.evidence",
        "data": {"source": "helios-brief.md", "score": 0.93},
        "occurred_at": "2026-11-11T12:00:01Z",
    },
    {
        "schema_version": "eventium.chat.event.v1",
        "event_id": "e3",
        "request_id": "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
        "sequence": 3,
        "type": "response.delta",
        "data": {"delta": "Helios ships in March."},
        "occurred_at": "2026-11-11T12:00:02Z",
    },
    {
        "schema_version": "eventium.chat.event.v1",
        "event_id": "e4",
        "request_id": "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee",
        "sequence": 4,
        "type": "done",
        "data": {"message_id": "m1"},
        "occurred_at": "2026-11-11T12:00:03Z",
    },
]

WORKSPACE = "0b1d1b2a-0000-4000-8000-000000000001"


def full_gateway() -> MockGateway:
    """A mock wired for every operation the examples touch."""

    gateway = MockGateway()
    gateway.route("GET", "/api/health", json_body={"status": "ok", "commit_sha": "deadbee"})
    gateway.route("GET", "/api/health/deps", json_body={"supabase": "ok"})
    gateway.route(
        "GET",
        "/api/public-config",
        json_body={"mcp_url": "https://mcp.eventium.ai/mcp", "feature_flags": {}},
    )
    gateway.route(
        "GET",
        "/api/me/scopes",
        json_body={
            "scopes": [
                {"id": WORKSPACE, "kind": "workspace", "name": "Orion Test"},
                {"id": "p1", "kind": "project", "name": "Helios"},
            ]
        },
    )
    gateway.route(
        "GET",
        "/api/me/capabilities",
        json_body={
            "schema_version": "capability.v1",
            "capabilities": {"apex_workspace": True, "chat": True, "runtime_admin": False},
        },
    )
    gateway.route(
        "GET",
        "/api/webhooks/events",
        json_body={"events": [{"type": "chat.completed"}, {"type": "webhook.test"}]},
    )
    gateway.route(
        "POST",
        "/api/webhooks/endpoints",
        json_body={"id": "wh1", "url": "https://example.test/eventium-hook",
                   "events": ["chat.completed", "webhook.test"], "active": True},
    )
    gateway.route("POST", "/api/webhooks/test", json_body={"queued": True})
    gateway.route(
        "GET",
        "/api/webhooks/deliveries",
        json_body={
            "deliveries": [
                {"id": "d1", "endpoint_id": "wh1", "event_type": "webhook.test",
                 "status": "delivered", "response_status": 200}
            ]
        },
    )
    gateway.route(
        "PATCH",
        "/api/webhooks/endpoints/wh1",
        json_body={"id": "wh1", "active": False},
        contract_path="/api/webhooks/endpoints/{endpoint_id}",
    )
    gateway.route(
        "DELETE",
        "/api/webhooks/endpoints/wh1",
        json_body={"deleted": True},
        contract_path="/api/webhooks/endpoints/{endpoint_id}",
    )
    gateway.route("POST", "/api/documents/ingest", status=202, json_body={"job_id": "j1"})
    gateway.route("POST", "/api/media/uploads/init", json_body={"upload_id": "u1"})
    gateway.route_handler(
        "POST",
        "/api/chat/threads",
        lambda request: httpx.Response(
            201,
            json={
                "id": "t-{}".format(json.loads(request.content)["client_thread_id"][:8]),
                "client_thread_id": json.loads(request.content)["client_thread_id"],
            },
        ),
    )
    gateway.route("GET", "/api/chat/threads", json_body={"threads": []})
    gateway.route_handler(
        "POST",
        "/api/chat/stream",
        lambda _request: httpx.Response(
            200, content=ndjson(CHAT_EVENTS), headers={"Content-Type": "application/x-ndjson"}
        ),
    )
    return gateway


@pytest.fixture
def example_client():
    gateway = full_gateway()
    with eventium.Eventium(
        api_key="evk_example",
        base_url="https://api.eventium.test",
        transport=gateway.transport(),
        max_retries=0,
    ) as client:
        yield client, gateway


def test_every_example_file_is_covered_by_a_test():
    # If an example is added without a test, this fails rather than letting an
    # unexecuted example ship.
    covered = {
        "quickstart.py",
        "discover_scopes.py",
        "streaming_chat.py",
        "webhooks.py",
        "error_handling.py",
        "async_usage.py",
        "retries_and_timeouts.py",
    }
    assert {path.name for path in EXAMPLE_FILES} == covered


def test_every_example_imports_cleanly():
    for path in EXAMPLE_FILES:
        module = load(path.name)
        assert hasattr(module, "run"), f"{path.name} has no run()"
        assert hasattr(module, "main"), f"{path.name} has no main()"


def test_quickstart(example_client):
    client, _gateway = example_client
    result = load("quickstart.py").run(client)
    assert result == {"healthy": True, "authenticated": True, "scopes": 2}


def test_quickstart_without_a_credential():
    gateway = full_gateway()
    with eventium.Eventium(
        base_url="https://api.eventium.test", transport=gateway.transport()
    ) as client:
        result = load("quickstart.py").run(client)
    assert result["authenticated"] is False


def test_discover_scopes(example_client):
    client, _gateway = example_client
    result = load("discover_scopes.py").run(client)
    assert result["workspace"] == WORKSPACE
    assert result["capabilities"] == 2  # apex_workspace and chat, not runtime_admin


def test_discover_scopes_handles_an_unowned_scope(example_client):
    client, gateway = example_client
    gateway.route("GET", "/api/me/capabilities", status=404, json_body={"error": "unknown scope"})
    result = load("discover_scopes.py").run(client)
    assert result["capabilities"] == 0


def test_discover_scopes_does_not_read_a_503_as_no_access(example_client):
    client, gateway = example_client
    gateway.route("GET", "/api/me/capabilities", status=503, json_body={"error": "down"})
    with pytest.raises(eventium.ServiceUnavailableError):
        load("discover_scopes.py").run(client)


def test_streaming_chat(example_client):
    client, _gateway = example_client
    result = load("streaming_chat.py").run(client)
    assert result["text"] == "Helios ships in March."
    assert result["evidence_count"] == 1
    assert result["grounded"] is True
    assert result["completed"] is True


def test_streaming_chat_resume(example_client):
    client, gateway = example_client
    module = load("streaming_chat.py")
    assert module.resume(client, message="hi", last_event_id="e2") == "Helios ships in March."
    assert gateway.last.headers["last-event-id"] == "e2"


def test_streaming_chat_stop_early(example_client):
    client, _gateway = example_client
    module = load("streaming_chat.py")
    text = module.stop_early(client, message="hi", max_chars=5)
    assert text == "Helios ships in March."  # the first delta already exceeds 5 chars


def test_streaming_chat_reports_a_truncated_stream(example_client):
    client, gateway = example_client
    gateway.route_handler(
        "POST",
        "/api/chat/stream",
        lambda _r: httpx.Response(
            200,
            content=ndjson(CHAT_EVENTS[:3]),
            headers={"Content-Type": "application/x-ndjson"},
        ),
    )
    with pytest.raises(eventium.StreamError) as caught:
        load("streaming_chat.py").run(client)
    assert caught.value.code == "STREAM_TRUNCATED"


def test_webhooks_lifecycle(example_client):
    client, gateway = example_client
    result = load("webhooks.py").run(client)
    assert result == {"registered": True, "deliveries": 1}
    # The endpoint is deactivated, then deleted: the example cleans up after
    # itself, which a published example must.
    assert gateway.count("DELETE", "/api/webhooks/endpoints/wh1") == 1


def test_webhooks_cleans_up_even_when_the_test_send_fails(example_client):
    client, gateway = example_client
    gateway.route("POST", "/api/webhooks/test", status=500, json_body={"error": "boom"})
    with pytest.raises(eventium.ServerError):
        load("webhooks.py").run(client)
    assert gateway.count("DELETE", "/api/webhooks/endpoints/wh1") == 1


def test_error_handling_on_success(example_client):
    client, _gateway = example_client
    assert load("error_handling.py").run(client) == {"ingest": "ok"}


@pytest.mark.parametrize(
    "status,body,expected",
    [
        (401, {"error": "Invalid API key"}, "fix-credential"),
        (404, {"error": "no such project"}, "check-identifier"),
        (409, {"error": "already exists"}, "reconcile-state"),
        (400, {"error": "bad field"}, "fix-request"),
        (422, {"error": "unprocessable"}, "fix-request"),
        (500, {"error": "boom"}, "retry-later"),
    ],
)
def test_error_handling_classifies_each_failure(example_client, status, body, expected):
    client, gateway = example_client
    gateway.route("POST", "/api/documents/ingest", status=status, json_body=body)
    assert load("error_handling.py").run(client) == {"ingest": expected}


def test_error_handling_distinguishes_a_gate_from_an_outage(example_client):
    from conftest import canonical_error

    client, gateway = example_client
    gateway.route(
        "POST",
        "/api/documents/ingest",
        status=503,
        json_body=canonical_error("PLAN_LIMITS_NOT_CONFIGURED", "gate", retryable=False),
    )
    assert load("error_handling.py").run(client) == {"ingest": "escalate-dependency-gate"}

    gateway.route("POST", "/api/documents/ingest", status=503, json_body={"error": "restarting"})
    assert load("error_handling.py").run(client) == {"ingest": "retry-later"}


def test_error_handling_separates_scope_from_plan_and_membership(example_client):
    from conftest import canonical_error

    client, gateway = example_client
    cases = [
        (canonical_error("SUBSCRIPTION_REQUIRED", "pay"), "upgrade-plan"),
        (canonical_error("SCOPE_NOT_PERMITTED", "narrow", capability="doc_write"),
         "widen-key-scope"),
        (canonical_error("NOT_A_MEMBER", "outside"), "check-membership"),
    ]
    for body, expected in cases:
        gateway.route("POST", "/api/documents/ingest", status=403, json_body=body)
        assert load("error_handling.py").run(client) == {"ingest": expected}


def test_retries_and_timeouts(example_client):
    client, _gateway = example_client
    result = load("retries_and_timeouts.py").run(client)
    assert result == {"upload": True, "idempotent_thread": True}


def test_retries_and_timeouts_client_builders_are_constructible():
    module = load("retries_and_timeouts.py")
    for builder in (
        module.build_interactive_client,
        module.build_streaming_client,
        module.build_batch_client,
    ):
        client = builder()
        assert client.base_url == "https://api.eventium.ai"
        client.close()


async def test_async_usage():
    gateway = full_gateway()
    async with eventium.AsyncEventium(
        api_key="evk_example",
        base_url="https://api.eventium.test",
        transport=gateway.transport(),
        max_retries=0,
    ) as client:
        result = await load("async_usage.py").run(client)
    assert result["healthy"] is True
    assert result["answer"] == "Helios ships in March."
    assert result["completed"] is True


async def test_async_bounded_fan_out():
    gateway = full_gateway()
    module = load("async_usage.py")
    async with eventium.AsyncEventium(
        api_key="evk_example",
        base_url="https://api.eventium.test",
        transport=gateway.transport(),
        max_retries=0,
    ) as client:
        answers = await module.bounded_fan_out(client, ["a", "b", "c"], limit=2)
    assert answers == ["Helios ships in March."] * 3


def test_readme_code_blocks_reference_only_real_methods():
    """Guard the README the same way, since it is the first thing read."""

    import re

    readme = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")
    calls = set(re.findall(r"client\.([A-Za-z_][\w.]*)\(", readme))
    with eventium.Eventium(api_key="evk_x") as client:
        for call in sorted(calls):
            target: Any = client
            for part in call.split("."):
                assert hasattr(target, part), (
                    f"README references client.{call}, which does not exist"
                )
                target = getattr(target, part)
            assert callable(target), f"client.{call} is not callable"
