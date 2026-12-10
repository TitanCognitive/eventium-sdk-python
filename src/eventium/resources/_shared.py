"""Request construction shared by the synchronous and asynchronous resources.

Every operation's path, body shaping and client-side validation lives here, so
the two client flavours differ only in where they put ``await``. A validation
rule written in one and forgotten in the other is the failure mode this file
exists to prevent.

Client-side validation is kept to what is cheap and certain: a required
argument that is empty, an enum the contract closes, a path segment that would
change which resource is addressed. Anything the server decides -- entitlement,
quota, whether a workspace exists -- is left to the server, because a client
that guesses at those will eventually refuse a call the server would allow.
"""

from __future__ import annotations

import re
import uuid
from typing import Any, Dict, Iterable, List, Mapping, Optional
from urllib.parse import quote

__all__ = [
    "PATHS",
    "require_text",
    "path_segment",
    "new_client_thread_id",
    "thread_create_body",
    "chat_stream_body",
    "api_key_create_body",
    "webhook_endpoint_create_body",
    "webhook_endpoint_update_body",
    "webhook_test_body",
    "documents_ingest_body",
    "mcp_install_body",
    "mcp_invoke_body",
    "skill_install_body",
    "selection_body",
]

#: Every path this SDK calls, named once. ``tests/test_contract_coverage.py``
#: asserts each one is present in the pinned OpenAPI document, so a typo or an
#: operation that was never published cannot reach a release.
PATHS: Dict[str, str] = {
    "health": "/api/health",
    "health_deps": "/api/health/deps",
    "public_config": "/api/public-config",
    "auth_session": "/api/auth/session",
    "auth_logout": "/api/auth/logout",
    "me_scopes": "/api/me/scopes",
    "me_capabilities": "/api/me/capabilities",
    "api_keys": "/api/api-keys",
    "api_key_item": "/api/api-keys/{key_id}",
    "chat_threads": "/api/chat/threads",
    "chat_stream": "/api/chat/stream",
    "webhook_events": "/api/webhooks/events",
    "webhook_endpoints": "/api/webhooks/endpoints",
    "webhook_endpoint_item": "/api/webhooks/endpoints/{endpoint_id}",
    "webhook_deliveries": "/api/webhooks/deliveries",
    "webhook_test": "/api/webhooks/test",
    "mcp_tools": "/api/mcp/tools",
    "mcp_tools_install": "/api/mcp/tools/install",
    "mcp_tools_invoke": "/api/mcp/tools/invoke",
    "skills": "/api/skills",
    "skills_install": "/api/skills/install",
    "marketplace_listings": "/api/marketplace/listings",
    "marketplace_install": "/api/marketplace/listings/{listing_id}/install",
    "documents_ingest": "/api/documents/ingest",
    "dev_agent_models": "/api/dev/agent/models",
    "dev_agent_turn": "/api/dev/agent/turn",
    "developer_mcp_test_catalog": "/api/developer/mcp-test/catalog",
    "media_uploads_init": "/api/media/uploads/init",
    "workspace_agent_selection": "/api/workspaces/{workspace_id}/agent-selection",
    "workspace_memory_selection": "/api/workspaces/{workspace_id}/memory-selection",
}

#: Thread modes the contract closes to exactly these two values.
THREAD_MODES = frozenset({"single", "multi"})

_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def require_text(value: Any, name: str) -> str:
    """Return ``value`` as a non-empty string, or raise ``ValueError``.

    Raised locally rather than sent, because an empty required field is
    always the caller's bug and a round trip to learn that wastes a request
    and, on a rate-limited key, part of a budget.
    """

    if value is None:
        raise ValueError(f"{name} is required")
    text = str(value).strip()
    if not text:
        raise ValueError(f"{name} must not be empty")
    return text


def require_uuid(value: Any, name: str) -> str:
    """Return ``value`` as a canonical UUID string, or raise ``ValueError``."""

    text = require_text(value, name)
    if not _UUID_RE.match(text):
        raise ValueError(
            f"{name} must be a UUID, received {text[:64]!r}"
        )
    return text


def path_segment(value: Any, name: str) -> str:
    """Percent-encode one path segment.

    A raw identifier interpolated into a path lets ``../`` or a ``?`` change
    which operation is called. Encoding keeps the request pointed at the
    resource the caller named; ``safe=""`` means ``/`` is encoded too.
    """

    return quote(require_text(value, name), safe="")


def new_client_thread_id() -> str:
    """Mint a ``client_thread_id``.

    ``POST /api/chat/threads`` requires one and the gateway stores it as the
    thread's ``source_id``, so re-sending the same value returns the existing
    thread instead of creating a duplicate. That makes thread creation
    naturally idempotent, and it is why this is a caller-supplied id rather
    than something the server generates.
    """

    return str(uuid.uuid4())


def _string_list(values: Any, name: str) -> List[str]:
    if values is None:
        return []
    if isinstance(values, str):
        raise ValueError(
            f"{name} must be a list of strings, not a single string"
        )
    if not isinstance(values, Iterable):
        raise ValueError(f"{name} must be a list of strings")
    out: List[str] = []
    for index, value in enumerate(values):
        out.append(require_text(value, f"{name}[{index}]"))
    return out


def thread_create_body(
    *,
    mode: str = "single",
    client_thread_id: Optional[str] = None,
    title: Optional[str] = None,
    workspace_id: Optional[str] = None,
    project_id: Optional[str] = None,
    channel_id: Optional[str] = None,
    extra: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Build the ``POST /api/chat/threads`` body.

    ``schema_version`` is pinned to ``"1.0"`` by the contract and is not a
    caller argument: letting callers set it would let them send a version this
    SDK has not been tested against.
    """

    if mode not in THREAD_MODES:
        raise ValueError(
            f"mode must be one of {sorted(THREAD_MODES)}, received {mode!r}"
        )
    body: Dict[str, Any] = {
        "schema_version": "1.0",
        "client_thread_id": require_uuid(
            client_thread_id or new_client_thread_id(), "client_thread_id"
        ),
        "mode": mode,
    }
    # These four are nullable in the contract, so an explicit None is a
    # meaningful value and must survive rather than being pruned.
    if title is not None:
        body["title"] = str(title)
    for name, value in (
        ("workspace_id", workspace_id),
        ("project_id", project_id),
        ("channel_id", channel_id),
    ):
        if value is not None:
            body[name] = require_uuid(value, name)
    if extra:
        body.update(dict(extra))
    return body


def chat_stream_body(
    *,
    message: str,
    thread_id: Optional[str] = None,
    workspace_id: Optional[str] = None,
    project_id: Optional[str] = None,
    channel_id: Optional[str] = None,
    extra: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Build the ``POST /api/chat/stream`` body.

    The contract describes this request body as an open object, so ``extra``
    is the supported way to pass a field this SDK release does not name --
    rather than the SDK blocking a field the gateway already accepts.
    """

    body: Dict[str, Any] = {"message": require_text(message, "message")}
    if thread_id is not None:
        body["thread_id"] = require_text(thread_id, "thread_id")
    if workspace_id is not None:
        body["workspace_id"] = require_uuid(workspace_id, "workspace_id")
    if project_id is not None:
        body["project_id"] = require_uuid(project_id, "project_id")
    if channel_id is not None:
        body["channel_id"] = require_uuid(channel_id, "channel_id")
    if extra:
        body.update(dict(extra))
    return body


def api_key_create_body(
    *,
    name: str,
    scopes: Optional[Iterable[str]] = None,
    extra: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Build the ``POST /api/api-keys`` body."""

    body: Dict[str, Any] = {"name": require_text(name, "name")}
    resolved = _string_list(scopes, "scopes")
    if resolved:
        body["scopes"] = resolved
    if extra:
        body.update(dict(extra))
    return body


def webhook_endpoint_create_body(
    *,
    url: str,
    events: Iterable[str],
    description: Optional[str] = None,
    extra: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Build the ``POST /api/webhooks/endpoints`` body.

    An ``https`` destination is required unless it is plainly a local
    receiver. A webhook payload carries tenant data and a signature; posting
    it to ``http://`` on the public internet discloses both, and the server
    cannot tell whether the caller meant it.
    """

    destination = require_text(url, "url")
    if not destination.startswith(("http://", "https://")):
        raise ValueError(f"url must be an http(s) URL, received {destination!r}")
    if destination.startswith("http://"):
        host = destination[len("http://") :].split("/")[0].split(":")[0].lower()
        if host not in {"localhost", "127.0.0.1", "::1", "[::1]"}:
            raise ValueError(
                "Refusing to register a plaintext http:// webhook destination "
                f"({host}): deliveries carry tenant data and a signature. Use "
                "https://, or a localhost receiver for development."
            )
    selected = _string_list(events, "events")
    if not selected:
        raise ValueError(
            "events must name at least one event type; list the available "
            "types with client.webhooks.event_types()"
        )
    body: Dict[str, Any] = {"url": destination, "events": selected}
    if description is not None:
        body["description"] = str(description)
    if extra:
        body.update(dict(extra))
    return body


def webhook_endpoint_update_body(
    *,
    url: Optional[str] = None,
    events: Optional[Iterable[str]] = None,
    active: Optional[bool] = None,
    extra: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Build the ``PATCH /api/webhooks/endpoints/{id}`` body.

    Refuses an empty patch: ``PATCH`` with ``{}`` spends a request to change
    nothing, and is almost always a caller passing an argument that was
    ``None`` by accident.
    """

    body: Dict[str, Any] = {}
    if url is not None:
        body["url"] = require_text(url, "url")
    if events is not None:
        body["events"] = _string_list(events, "events")
    if active is not None:
        body["active"] = bool(active)
    if extra:
        body.update(dict(extra))
    if not body:
        raise ValueError(
            "Supply at least one of url, events or active to update an endpoint"
        )
    return body


def webhook_test_body(
    *,
    event_type: str = "webhook.test",
    data: Optional[Mapping[str, Any]] = None,
    endpoint_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Build the ``POST /api/webhooks/test`` body."""

    body: Dict[str, Any] = {"event_type": require_text(event_type, "event_type")}
    if data is not None:
        body["data"] = dict(data)
    if endpoint_id is not None:
        body["endpoint_id"] = require_text(endpoint_id, "endpoint_id")
    return body


def documents_ingest_body(
    *,
    content: Optional[str] = None,
    url: Optional[str] = None,
    title: Optional[str] = None,
    workspace_id: Optional[str] = None,
    project_id: Optional[str] = None,
    extra: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Build the ``POST /api/documents/ingest`` body.

    Exactly one source is required. Sending both leaves it to the server to
    pick, and which one it picks is not in the contract.
    """

    if (content is None) == (url is None):
        raise ValueError("Pass exactly one of content= or url=")
    body: Dict[str, Any] = {}
    if content is not None:
        body["content"] = require_text(content, "content")
    if url is not None:
        body["url"] = require_text(url, "url")
    if title is not None:
        body["title"] = str(title)
    if workspace_id is not None:
        body["workspace_id"] = require_uuid(workspace_id, "workspace_id")
    if project_id is not None:
        body["project_id"] = require_uuid(project_id, "project_id")
    if extra:
        body.update(dict(extra))
    return body


def mcp_install_body(
    *, tool: str, scope: Optional[str] = None, extra: Optional[Mapping[str, Any]] = None
) -> Dict[str, Any]:
    """Build the ``POST /api/mcp/tools/install`` body."""

    body: Dict[str, Any] = {"tool": require_text(tool, "tool")}
    if scope is not None:
        body["scope"] = require_text(scope, "scope")
    if extra:
        body.update(dict(extra))
    return body


def mcp_invoke_body(
    *,
    tool: str,
    arguments: Optional[Mapping[str, Any]] = None,
    extra: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Build the ``POST /api/mcp/tools/invoke`` body."""

    body: Dict[str, Any] = {"tool": require_text(tool, "tool")}
    if arguments is not None:
        body["arguments"] = dict(arguments)
    if extra:
        body.update(dict(extra))
    return body


def skill_install_body(
    *, skill: str, scope: Optional[str] = None, extra: Optional[Mapping[str, Any]] = None
) -> Dict[str, Any]:
    """Build the ``POST /api/skills/install`` body."""

    body: Dict[str, Any] = {"skill": require_text(skill, "skill")}
    if scope is not None:
        body["scope"] = require_text(scope, "scope")
    if extra:
        body.update(dict(extra))
    return body


def selection_body(
    *, selection: Mapping[str, Any], name: str = "selection"
) -> Dict[str, Any]:
    """Pass through a workspace agent/memory selection body.

    The contract does not publish a schema for either selection request, so
    this SDK forwards the caller's mapping unchanged rather than inventing
    field names. Refusing an empty body is the one rule that is safe to apply
    without a schema.
    """

    if not isinstance(selection, Mapping) or not selection:
        raise ValueError(f"{name} must be a non-empty mapping")
    return dict(selection)
