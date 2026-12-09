"""Typed response models.

Every model keeps the decoded JSON it was built from in :attr:`Model.raw`.
The Eventium contract marks several responses ``additionalProperties: true``
and the gateway is deployed continuously, so a model that dropped unknown
fields would quietly lose data between a server release and an SDK release.
Known fields are typed and attribute-accessed; everything else stays
reachable and is never silently discarded.

Models are deliberately permissive on input: a missing optional field becomes
``None`` rather than raising. A response that is not a JSON object at all is
the one shape that *is* rejected, by :class:`~eventium._errors.APIResponseValidationError`
at the call site, because that means the contract was not met.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Mapping, Optional, Union

__all__ = [
    "Model",
    "Health",
    "DependencyHealth",
    "PublicConfig",
    "Scope",
    "ScopeList",
    "CapabilityDocument",
    "ApiKey",
    "CreatedApiKey",
    "WebhookEventType",
    "WebhookEndpoint",
    "WebhookDelivery",
    "WebhookTestResult",
    "Thread",
    "ThreadList",
    "ChatEvent",
    "McpTool",
    "McpToolList",
    "DocumentIngestReceipt",
    "MarketplaceListing",
]


def _as_mapping(value: Any, context: str) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    raise TypeError(
        f"{context} expected a JSON object, received {type(value).__name__}"
    )


@dataclass
class Model:
    """Base for every response model.

    Subclasses declare the fields the contract documents. ``raw`` holds the
    full decoded body so a caller is never blocked by a field this SDK release
    does not yet name.
    """

    raw: Dict[str, Any] = field(default_factory=dict, repr=False)

    def __getitem__(self, key: str) -> Any:
        return self.raw[key]

    def get(self, key: str, default: Any = None) -> Any:
        """Read a field by name, including one this model does not type."""

        return self.raw.get(key, default)

    def to_dict(self) -> Dict[str, Any]:
        """Return the decoded response body, unchanged."""

        return dict(self.raw)


@dataclass
class Health(Model):
    """``GET /api/health``."""

    #: ``Union`` because the gateway has answered both ``{"status": "ok"}``
    #: and a boolean ``{"ok": true}`` across releases, and a client that typed
    #: only the string form reports the boolean form as unhealthy.
    status: Union[str, bool, None] = None
    commit_sha: Optional[str] = None

    @classmethod
    def from_payload(cls, payload: Any) -> "Health":
        data = _as_mapping(payload, "Health")
        return cls(
            raw=dict(data),
            status=data.get("status") or data.get("ok"),
            commit_sha=data.get("commit_sha"),
        )

    @property
    def healthy(self) -> bool:
        """True when the gateway reported a healthy status.

        ``/api/health`` has used both ``{"status": "ok"}`` and a boolean
        ``ok`` across releases, so both are accepted; anything else is
        reported as not healthy rather than guessed at.
        """

        if isinstance(self.status, bool):
            return self.status
        return str(self.status or "").lower() in {"ok", "healthy", "pass", "up"}


@dataclass
class DependencyHealth(Model):
    """``GET /api/health/deps``."""

    @classmethod
    def from_payload(cls, payload: Any) -> "DependencyHealth":
        return cls(raw=dict(_as_mapping(payload, "DependencyHealth")))


@dataclass
class PublicConfig(Model):
    """``GET /api/public-config`` -- unauthenticated service metadata."""

    mcp_url: Optional[str] = None
    mcp_hub_url: Optional[str] = None
    feature_flags: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_payload(cls, payload: Any) -> "PublicConfig":
        data = _as_mapping(payload, "PublicConfig")
        flags = data.get("feature_flags")
        return cls(
            raw=dict(data),
            mcp_url=data.get("mcp_url"),
            mcp_hub_url=data.get("mcp_hub_url"),
            feature_flags=dict(flags) if isinstance(flags, Mapping) else {},
        )


@dataclass
class Scope(Model):
    """One entry from ``GET /api/me/scopes``.

    A "scope" here is an addressable context the credential may act in -- a
    workspace, a project or a channel -- not an OAuth permission string.
    """

    id: Optional[str] = None
    kind: Optional[str] = None
    name: Optional[str] = None

    @classmethod
    def from_payload(cls, payload: Any) -> "Scope":
        data = _as_mapping(payload, "Scope")
        return cls(
            raw=dict(data),
            id=data.get("id") or data.get("scope_id") or data.get("workspace_id"),
            kind=data.get("kind") or data.get("scope_kind") or data.get("type"),
            name=data.get("name") or data.get("title"),
        )


@dataclass
class ScopeList(Model):
    """``GET /api/me/scopes`` -- the scope page."""

    items: List[Scope] = field(default_factory=list)

    @classmethod
    def from_payload(cls, payload: Any) -> "ScopeList":
        data = _as_mapping(payload, "ScopeList")
        raw_items = _first_list(data, ("scopes", "items", "data", "results"))
        return cls(
            raw=dict(data),
            items=[Scope.from_payload(item) for item in raw_items if isinstance(item, Mapping)],
        )

    def __iter__(self) -> Iterator[Scope]:
        return iter(self.items)

    def __len__(self) -> int:
        return len(self.items)


@dataclass
class CapabilityDocument(Model):
    """``GET /api/me/capabilities`` -- one CapabilityDocumentV1."""

    schema_version: Optional[str] = None
    capabilities: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_payload(cls, payload: Any) -> "CapabilityDocument":
        data = _as_mapping(payload, "CapabilityDocument")
        caps = data.get("capabilities")
        return cls(
            raw=dict(data),
            schema_version=data.get("schema_version"),
            capabilities=dict(caps) if isinstance(caps, Mapping) else {},
        )

    def allows(self, capability: str) -> bool:
        """Whether ``capability`` is present and truthy in this document.

        A capability the document does not mention reads as not granted. The
        server enforces entitlement regardless; this is for branching in a
        client, never for making an access decision of your own.
        """

        value = self.capabilities.get(capability)
        if isinstance(value, Mapping):
            return bool(value.get("granted", value.get("active", True)))
        return bool(value)


@dataclass
class ApiKey(Model):
    """One API key's metadata. The secret is never present here."""

    id: Optional[str] = None
    name: Optional[str] = None
    active: Optional[bool] = None
    created_at: Optional[str] = None
    last_used_at: Optional[str] = None
    scopes: List[str] = field(default_factory=list)

    @classmethod
    def from_payload(cls, payload: Any) -> "ApiKey":
        data = _as_mapping(payload, "ApiKey")
        scopes = data.get("scopes")
        return cls(
            raw=dict(data),
            id=data.get("id") or data.get("key_id"),
            name=data.get("name"),
            active=data.get("active"),
            created_at=data.get("created_at"),
            last_used_at=data.get("last_used_at"),
            scopes=[str(s) for s in scopes] if isinstance(scopes, list) else [],
        )


@dataclass
class CreatedApiKey(Model):
    """``POST /api/api-keys`` -- the one response that carries a secret.

    :attr:`key` is returned once and never again. ``repr`` of this object
    masks it, so printing the result of a create call does not write a live
    credential into a log.
    """

    key: Optional[str] = field(default=None, repr=False)
    id: Optional[str] = None
    name: Optional[str] = None

    @classmethod
    def from_payload(cls, payload: Any) -> "CreatedApiKey":
        data = _as_mapping(payload, "CreatedApiKey")
        return cls(
            raw=dict(data),
            key=data.get("key") or data.get("api_key"),
            id=data.get("id") or data.get("key_id"),
            name=data.get("name"),
        )

    def __repr__(self) -> str:
        from ._redaction import mask

        return f"CreatedApiKey(id={self.id!r}, name={self.name!r}, key={mask(self.key)})"


@dataclass
class WebhookEventType(Model):
    """One entry from the webhook event catalogue."""

    type: Optional[str] = None
    description: Optional[str] = None

    @classmethod
    def from_payload(cls, payload: Any) -> "WebhookEventType":
        if isinstance(payload, str):
            return cls(raw={"type": payload}, type=payload)
        data = _as_mapping(payload, "WebhookEventType")
        return cls(
            raw=dict(data),
            type=data.get("type") or data.get("event_type") or data.get("name"),
            description=data.get("description"),
        )


@dataclass
class WebhookEndpoint(Model):
    """A registered delivery destination."""

    id: Optional[str] = None
    url: Optional[str] = None
    events: List[str] = field(default_factory=list)
    active: Optional[bool] = None
    created_at: Optional[str] = None

    @classmethod
    def from_payload(cls, payload: Any) -> "WebhookEndpoint":
        data = _as_mapping(payload, "WebhookEndpoint")
        events = data.get("events")
        return cls(
            raw=dict(data),
            id=data.get("id") or data.get("endpoint_id"),
            url=data.get("url"),
            events=[str(e) for e in events] if isinstance(events, list) else [],
            active=data.get("active"),
            created_at=data.get("created_at"),
        )


@dataclass
class WebhookDelivery(Model):
    """One delivery attempt record."""

    id: Optional[str] = None
    endpoint_id: Optional[str] = None
    event_type: Optional[str] = None
    status: Optional[str] = None
    response_status: Optional[int] = None
    created_at: Optional[str] = None

    @classmethod
    def from_payload(cls, payload: Any) -> "WebhookDelivery":
        data = _as_mapping(payload, "WebhookDelivery")
        return cls(
            raw=dict(data),
            id=data.get("id") or data.get("delivery_id"),
            endpoint_id=data.get("endpoint_id"),
            event_type=data.get("event_type") or data.get("type"),
            status=data.get("status"),
            response_status=data.get("response_status"),
            created_at=data.get("created_at"),
        )


@dataclass
class WebhookTestResult(Model):
    """``POST /api/webhooks/test`` -- the test event was queued."""

    queued: Optional[bool] = None
    event_type: Optional[str] = None

    @classmethod
    def from_payload(cls, payload: Any) -> "WebhookTestResult":
        data = _as_mapping(payload, "WebhookTestResult")
        return cls(
            raw=dict(data),
            queued=data.get("queued", data.get("ok")),
            event_type=data.get("event_type") or data.get("type"),
        )


@dataclass
class Thread(Model):
    """A normalised chat thread (ThreadV1)."""

    id: Optional[str] = None
    client_thread_id: Optional[str] = None
    title: Optional[str] = None
    mode: Optional[str] = None
    workspace_id: Optional[str] = None
    project_id: Optional[str] = None
    channel_id: Optional[str] = None
    created_at: Optional[str] = None

    @classmethod
    def from_payload(cls, payload: Any) -> "Thread":
        data = _as_mapping(payload, "Thread")
        return cls(
            raw=dict(data),
            id=data.get("id") or data.get("thread_id"),
            client_thread_id=data.get("client_thread_id"),
            title=data.get("title"),
            mode=data.get("mode"),
            workspace_id=data.get("workspace_id"),
            project_id=data.get("project_id"),
            channel_id=data.get("channel_id"),
            created_at=data.get("created_at"),
        )


@dataclass
class ThreadList(Model):
    """``GET /api/chat/threads`` -- the owner-scoped thread page."""

    items: List[Thread] = field(default_factory=list)

    @classmethod
    def from_payload(cls, payload: Any) -> "ThreadList":
        data = _as_mapping(payload, "ThreadList")
        raw_items = _first_list(data, ("threads", "items", "data", "results"))
        return cls(
            raw=dict(data),
            items=[Thread.from_payload(i) for i in raw_items if isinstance(i, Mapping)],
        )

    def __iter__(self) -> Iterator[Thread]:
        return iter(self.items)

    def __len__(self) -> int:
        return len(self.items)


@dataclass
class ChatEvent(Model):
    """One ``eventium.chat.event.v1`` record from a streamed chat response."""

    schema_version: Optional[str] = None
    event_id: Optional[str] = None
    request_id: Optional[str] = None
    sequence: Optional[int] = None
    type: Optional[str] = None
    data: Dict[str, Any] = field(default_factory=dict)
    occurred_at: Optional[str] = None

    #: Event types that end a stream. ``done`` is the only success terminal.
    TERMINAL = frozenset({"done", "error", "request.cancelled"})

    @classmethod
    def from_payload(cls, payload: Any) -> "ChatEvent":
        data = _as_mapping(payload, "ChatEvent")
        inner = data.get("data")
        return cls(
            raw=dict(data),
            schema_version=data.get("schema_version"),
            event_id=data.get("event_id"),
            request_id=data.get("request_id"),
            sequence=data.get("sequence"),
            type=data.get("type"),
            data=dict(inner) if isinstance(inner, Mapping) else {},
            occurred_at=data.get("occurred_at"),
        )

    @property
    def is_terminal(self) -> bool:
        return (self.type or "") in self.TERMINAL

    @property
    def text(self) -> str:
        """The incremental text of a ``response.delta`` event, else ``""``."""

        if self.type != "response.delta":
            return ""
        for key in ("delta", "text", "content"):
            value = self.data.get(key)
            if isinstance(value, str):
                return value
        return ""


@dataclass
class McpTool(Model):
    """One hosted MCP tool as the REST gateway lists it.

    This is the gateway's catalogue view. It is not an MCP protocol session;
    see ``eventium.mcp`` in the documentation for connecting an MCP client.
    """

    name: Optional[str] = None
    description: Optional[str] = None
    installed: Optional[bool] = None

    @classmethod
    def from_payload(cls, payload: Any) -> "McpTool":
        data = _as_mapping(payload, "McpTool")
        return cls(
            raw=dict(data),
            name=data.get("name") or data.get("tool"),
            description=data.get("description"),
            installed=data.get("installed"),
        )


@dataclass
class McpToolList(Model):
    """``GET /api/mcp/tools``."""

    items: List[McpTool] = field(default_factory=list)

    @classmethod
    def from_payload(cls, payload: Any) -> "McpToolList":
        data = _as_mapping(payload, "McpToolList")
        raw_items = _first_list(data, ("tools", "items", "data", "results"))
        return cls(
            raw=dict(data),
            items=[McpTool.from_payload(i) for i in raw_items if isinstance(i, Mapping)],
        )

    def __iter__(self) -> Iterator[McpTool]:
        return iter(self.items)

    def __len__(self) -> int:
        return len(self.items)


@dataclass
class DocumentIngestReceipt(Model):
    """``POST /api/documents/ingest`` -- 202, the request was accepted.

    The gateway returns ``document_id``, NOT ``job_id``. This model read only
    ``job_id`` or ``id``, so ``job_id`` was **always None** against the real
    server and the only identifier in the response was dropped from the typed
    surface -- while the SDK's own fixture mocked ``{"job_id": "j1"}``, so both
    sides matched a belief about the other and nothing was ever on the wire
    between them.

    ``job_id`` is kept as an alias rather than renamed: it is public API, and
    the gateway's spelling may yet change for a non-mock implementation.
    """

    job_id: Optional[str] = None
    document_id: Optional[str] = None
    status: Optional[str] = None

    @classmethod
    def from_payload(cls, payload: Any) -> "DocumentIngestReceipt":
        data = _as_mapping(payload, "DocumentIngestReceipt")
        # `document_id` is what the gateway sends today; `job_id`/`id` are kept
        # so a server that changes spelling does not silently return None here
        # the way this model did for `document_id`.
        identifier = (
            data.get("document_id") or data.get("job_id") or data.get("id")
        )
        return cls(
            raw=dict(data),
            job_id=identifier,
            document_id=data.get("document_id"),
            status=data.get("status"),
        )


@dataclass
class MarketplaceListing(Model):
    """One MarketplaceListingV1."""

    id: Optional[str] = None
    name: Optional[str] = None
    version: Optional[str] = None

    @classmethod
    def from_payload(cls, payload: Any) -> "MarketplaceListing":
        data = _as_mapping(payload, "MarketplaceListing")
        return cls(
            raw=dict(data),
            id=data.get("id") or data.get("listing_id"),
            name=data.get("name") or data.get("title"),
            version=data.get("version"),
        )


def _first_list(data: Mapping[str, Any], keys: "tuple[str, ...]") -> List[Any]:
    """Return the first list-valued key present, else ``[]``.

    The published contract describes these as "page" responses without naming
    the collection key for every one of them, and the deployed gateway is not
    uniform (``threads`` here, ``items`` there). Trying each known key is
    honest about that; inventing a single name and getting it wrong would
    return an empty list from a non-empty response.
    """

    for key in keys:
        value = data.get(key)
        if isinstance(value, list):
            return value
    return []
