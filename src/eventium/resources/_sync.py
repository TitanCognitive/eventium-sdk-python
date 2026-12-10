"""Synchronous resource namespaces.

One class per published API family. Each method maps to exactly one operation
in the pinned contract, named after what the operation does rather than after
its HTTP verb.

Families the published contract does **not** describe are absent rather than
stubbed. ``docs/API-SUPPORT-MATRIX.md`` records every one of them with the
evidence for why, which is the difference between an SDK that is small and an
SDK that is incomplete.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from .. import _pagination
from .._sse import AgentStream
from .._models import (
    ApiKey,
    CapabilityDocument,
    CreatedApiKey,
    DependencyHealth,
    DocumentIngestReceipt,
    Health,
    MarketplaceListing,
    McpToolList,
    PublicConfig,
    ScopeList,
    Thread,
    ThreadList,
    WebhookDelivery,
    WebhookEndpoint,
    WebhookEventType,
    WebhookTestResult,
)
from .._streaming import ChatStream
from . import _shared
from ._shared import PATHS

__all__ = [
    "HealthResource",
    "PlatformResource",
    "MeResource",
    "ApiKeysResource",
    "WebhooksResource",
    "ChatResource",
    "McpResource",
    "SkillsResource",
    "MarketplaceResource",
    "DocumentsResource",
    "MediaResource",
    "WorkspacesResource",
]


class _Resource:
    def __init__(self, client: Any) -> None:
        self._client = client

    def __repr__(self) -> str:  # pragma: no cover - formatting only
        return f"<{type(self).__name__}>"


class HealthResource(_Resource):
    """Gateway liveness. Both operations are unauthenticated."""

    def check(self) -> Health:
        """``GET /api/health`` -- gateway liveness and deployed commit."""

        return self._client.request_model(Health, "GET", PATHS["health"])

    def dependencies(self) -> DependencyHealth:
        """``GET /api/health/deps`` -- per-dependency health.

        A dependency reported unhealthy here is why an otherwise valid call
        may answer 503; check this before concluding a credential is at fault.
        """

        return self._client.request_model(DependencyHealth, "GET", PATHS["health_deps"])


class PlatformResource(_Resource):
    """Unauthenticated service metadata."""

    def config(self) -> PublicConfig:
        """``GET /api/public-config`` -- feature flags and service URLs.

        Includes ``mcp_url``, which is the hosted MCP endpoint an MCP client
        connects to. Reading it from here rather than hard-coding it means a
        redeployment cannot leave an integration pointed at the wrong host.
        """

        return self._client.request_model(PublicConfig, "GET", PATHS["public_config"])


class MeResource(_Resource):
    """The calling identity: what it can reach, and what it may do there."""

    def scopes(self) -> ScopeList:
        """``GET /api/me/scopes`` -- the contexts this credential can address.

        This is the SDK's project-discovery operation. Eventium's published
        contract has no ``/projects`` collection; the addressable workspace,
        project and channel contexts are what this operation returns. See
        ``docs/API-SUPPORT-MATRIX.md`` for the evidence and the open contract
        request.
        """

        return self._client.request_model(ScopeList, "GET", PATHS["me_scopes"])

    def capabilities(self, *, workspace_id: Optional[str] = None) -> CapabilityDocument:
        """``GET /api/me/capabilities`` -- one CapabilityDocumentV1.

        Answers 404 for a scope the credential does not own, and 503 when the
        entitlement authority is unreachable -- it fails closed rather than
        reporting an empty capability set, so do not read a 503 as "no access".
        """

        params: Dict[str, Any] = {}
        if workspace_id is not None:
            params["workspace_id"] = _shared.require_text(workspace_id, "workspace_id")
        return self._client.request_model(
            CapabilityDocument, "GET", PATHS["me_capabilities"], params=params
        )


class ApiKeysResource(_Resource):
    """Manage the credentials this identity uses for server-to-server calls."""

    def list(self) -> List[ApiKey]:
        """``GET /api/api-keys`` -- metadata for every key. No secrets."""

        payload = self._client.request("GET", PATHS["api_keys"])
        return [
            ApiKey.from_payload(item)
            for item in _pagination.page_items(payload)
            if isinstance(item, Mapping)
        ]

    def create(
        self,
        *,
        name: str,
        scopes: Optional[Iterable[str]] = None,
        extra: Optional[Mapping[str, Any]] = None,
    ) -> CreatedApiKey:
        """``POST /api/api-keys`` -- mint a key.

        The secret is in the response and nowhere else; store it before the
        object goes out of scope. ``repr`` masks it, so logging the result
        does not write a live credential to disk.

        Answers 403 when the plan does not permit another key.
        """

        body = _shared.api_key_create_body(name=name, scopes=scopes, extra=extra)
        return self._client.request_model(
            CreatedApiKey, "POST", PATHS["api_keys"], json_body=body
        )

    def delete(self, key_id: str) -> Any:
        """``DELETE /api/api-keys/{key_id}`` -- revoke a key immediately."""

        path = PATHS["api_key_item"].format(
            key_id=_shared.path_segment(key_id, "key_id")
        )
        return self._client.request("DELETE", path)


class WebhookEndpointsResource(_Resource):
    """Delivery destinations."""

    def list(self) -> List[WebhookEndpoint]:
        """``GET /api/webhooks/endpoints``."""

        payload = self._client.request("GET", PATHS["webhook_endpoints"])
        return [
            WebhookEndpoint.from_payload(item)
            for item in _pagination.page_items(payload)
            if isinstance(item, Mapping)
        ]

    def create(
        self,
        *,
        url: str,
        events: Iterable[str],
        description: Optional[str] = None,
        extra: Optional[Mapping[str, Any]] = None,
    ) -> WebhookEndpoint:
        """``POST /api/webhooks/endpoints`` -- register a destination.

        Refuses a plaintext ``http://`` destination outside localhost: a
        delivery carries tenant data and its signature.
        """

        body = _shared.webhook_endpoint_create_body(
            url=url, events=events, description=description, extra=extra
        )
        return self._client.request_model(
            WebhookEndpoint, "POST", PATHS["webhook_endpoints"], json_body=body
        )

    def update(
        self,
        endpoint_id: str,
        *,
        url: Optional[str] = None,
        events: Optional[Iterable[str]] = None,
        active: Optional[bool] = None,
        extra: Optional[Mapping[str, Any]] = None,
    ) -> WebhookEndpoint:
        """``PATCH /api/webhooks/endpoints/{endpoint_id}``."""

        body = _shared.webhook_endpoint_update_body(
            url=url, events=events, active=active, extra=extra
        )
        path = PATHS["webhook_endpoint_item"].format(
            endpoint_id=_shared.path_segment(endpoint_id, "endpoint_id")
        )
        return self._client.request_model(
            WebhookEndpoint, "PATCH", path, json_body=body
        )

    def delete(self, endpoint_id: str, *, hard: bool = False) -> Any:
        """``DELETE /api/webhooks/endpoints/{endpoint_id}``.

        ``hard=True`` requests permanent removal rather than deactivation.
        It defaults to ``False`` because the soft form is reversible and the
        contract offers no way to recover from the hard one.
        """

        path = PATHS["webhook_endpoint_item"].format(
            endpoint_id=_shared.path_segment(endpoint_id, "endpoint_id")
        )
        params = {"hard": "true"} if hard else None
        return self._client.request("DELETE", path, params=params)


class WebhooksResource(_Resource):
    """Event subscriptions, deliveries and the test emitter."""

    def __init__(self, client: Any) -> None:
        super().__init__(client)
        self.endpoints = WebhookEndpointsResource(client)

    def event_types(self) -> List[WebhookEventType]:
        """``GET /api/webhooks/events`` -- the subscribable event catalogue."""

        payload = self._client.request("GET", PATHS["webhook_events"])
        return [
            WebhookEventType.from_payload(item)
            for item in _pagination.page_items(payload)
        ]

    def deliveries(self, *, limit: Optional[int] = None) -> List[WebhookDelivery]:
        """``GET /api/webhooks/deliveries`` -- recent delivery attempts.

        ``limit`` is the only paging control in the published contract; there
        is no cursor, so this returns one page.
        """

        params: Dict[str, Any] = {}
        if limit is not None:
            if int(limit) < 1:
                raise ValueError("limit must be >= 1")
            params["limit"] = int(limit)
        payload = self._client.request(
            "GET", PATHS["webhook_deliveries"], params=params
        )
        return [
            WebhookDelivery.from_payload(item)
            for item in _pagination.page_items(payload)
            if isinstance(item, Mapping)
        ]

    def send_test(
        self,
        *,
        event_type: str = "webhook.test",
        data: Optional[Mapping[str, Any]] = None,
        endpoint_id: Optional[str] = None,
    ) -> WebhookTestResult:
        """``POST /api/webhooks/test`` -- queue a test delivery.

        Use it to exercise a receiver's signature verification against a real
        signed payload rather than a hand-built one.
        """

        body = _shared.webhook_test_body(
            event_type=event_type, data=data, endpoint_id=endpoint_id
        )
        return self._client.request_model(
            WebhookTestResult, "POST", PATHS["webhook_test"], json_body=body
        )


class ChatThreadsResource(_Resource):
    """Conversation threads."""

    def list(self) -> ThreadList:
        """``GET /api/chat/threads`` -- threads owned by this identity."""

        return self._client.request_model(ThreadList, "GET", PATHS["chat_threads"])

    def create(
        self,
        *,
        mode: str = "single",
        client_thread_id: Optional[str] = None,
        title: Optional[str] = None,
        workspace_id: Optional[str] = None,
        project_id: Optional[str] = None,
        channel_id: Optional[str] = None,
        extra: Optional[Mapping[str, Any]] = None,
    ) -> Thread:
        """``POST /api/chat/threads`` -- create a thread (201).

        ``client_thread_id`` is minted for you when omitted. Re-sending the
        same value returns the existing thread rather than creating a second
        one, which is what makes a retried create safe.
        """

        body = _shared.thread_create_body(
            mode=mode,
            client_thread_id=client_thread_id,
            title=title,
            workspace_id=workspace_id,
            project_id=project_id,
            channel_id=channel_id,
            extra=extra,
        )
        return self._client.request_model(
            Thread, "POST", PATHS["chat_threads"], json_body=body
        )


class ChatResource(_Resource):
    """Atlas-backed chat: threads, and the streamed turn."""

    def __init__(self, client: Any) -> None:
        super().__init__(client)
        self.threads = ChatThreadsResource(client)

    def stream(
        self,
        *,
        message: str,
        thread_id: Optional[str] = None,
        workspace_id: Optional[str] = None,
        project_id: Optional[str] = None,
        channel_id: Optional[str] = None,
        last_event_id: Optional[str] = None,
        request_id: Optional[str] = None,
        extra: Optional[Mapping[str, Any]] = None,
    ) -> ChatStream:
        """``POST /api/chat/stream`` -- run a turn, streaming NDJSON events.

        Returns a :class:`~eventium.ChatStream`. Use it as a context manager
        so the connection is released even if you stop reading early, which
        is also how you cancel a turn::

            with client.chat.stream(message="Hello") as stream:
                for event in stream:
                    print(event.text, end="")

        Pass ``last_event_id=stream.last_event_id`` to resume an interrupted
        stream instead of re-running the turn.
        """

        body = _shared.chat_stream_body(
            message=message,
            thread_id=thread_id,
            workspace_id=workspace_id,
            project_id=project_id,
            channel_id=channel_id,
            extra=extra,
        )
        return self._client.stream_ndjson(
            PATHS["chat_stream"],
            json_body=body,
            last_event_id=last_event_id,
            request_id=request_id,
        )


class McpToolsResource(_Resource):
    """The hosted MCP tool catalogue, as the REST gateway exposes it."""

    def list(self) -> McpToolList:
        """``GET /api/mcp/tools`` -- tools available to this identity."""

        return self._client.request_model(McpToolList, "GET", PATHS["mcp_tools"])

    def install(
        self,
        *,
        tool: str,
        scope: Optional[str] = None,
        extra: Optional[Mapping[str, Any]] = None,
    ) -> Any:
        """``POST /api/mcp/tools/install``."""

        body = _shared.mcp_install_body(tool=tool, scope=scope, extra=extra)
        return self._client.request("POST", PATHS["mcp_tools_install"], json_body=body)

    def invoke(
        self,
        *,
        tool: str,
        arguments: Optional[Mapping[str, Any]] = None,
        extra: Optional[Mapping[str, Any]] = None,
    ) -> Any:
        """``POST /api/mcp/tools/invoke`` -- invoke a tool over REST.

        This is the gateway's REST façade, not an MCP protocol session. To
        speak MCP, point an MCP client at the ``mcp_url`` from
        :meth:`PlatformResource.config`; see ``docs/MCP.md``.
        """

        body = _shared.mcp_invoke_body(tool=tool, arguments=arguments, extra=extra)
        return self._client.request("POST", PATHS["mcp_tools_invoke"], json_body=body)


class McpResource(_Resource):
    def __init__(self, client: Any) -> None:
        super().__init__(client)
        self.tools = McpToolsResource(client)


class SkillsResource(_Resource):
    """Installable skills."""

    def list(self) -> Any:
        """``GET /api/skills``.

        The contract describes the response as an open object, so the decoded
        body is returned unchanged rather than forced into a model this SDK
        would be guessing at.
        """

        return self._client.request("GET", PATHS["skills"])

    def install(
        self,
        *,
        skill: str,
        scope: Optional[str] = None,
        extra: Optional[Mapping[str, Any]] = None,
    ) -> Any:
        """``POST /api/skills/install``."""

        body = _shared.skill_install_body(skill=skill, scope=scope, extra=extra)
        return self._client.request("POST", PATHS["skills_install"], json_body=body)


class MarketplaceResource(_Resource):
    """Exchange listings: discovery, publication and installation."""

    def _listing_params(self, kind, category, limit, cursor):
        """Query parameters for ``GET /api/marketplace/listings``.

        Private so the sync/async parity gate does not see it as a public
        method; shared so the two cannot drift apart.
        """

        params: Dict[str, Any] = {}
        if kind is not None:
            params["kind"] = _shared.require_text(kind, "kind")
        if category is not None:
            params["category"] = _shared.require_text(category, "category")
        if limit is not None:
            if int(limit) < 1:
                raise ValueError("limit must be >= 1")
            params["limit"] = int(limit)
        if cursor is not None:
            params["cursor"] = _shared.require_text(cursor, "cursor")
        return params

    def list_listings(
        self,
        *,
        kind: Optional[str] = None,
        category: Optional[str] = None,
        limit: Optional[int] = None,
        cursor: Optional[str] = None,
    ) -> List[MarketplaceListing]:
        """``GET /api/marketplace/listings`` -- ONE PAGE of visible listings.

        This method previously sent no query parameters at all. That was
        correct against contract 34/39 and became a silent defect at 37/42,
        where the operation gained ``limit`` and ``cursor`` and its success
        schema became ``MarketplaceListingPage`` with a ``next_cursor``: the
        caller got page one, from a 200, with no way to learn that more
        existed and no way to ask for it.

        Use :meth:`list_listings_page` when you need the continuation token;
        this method deliberately still returns a plain list so existing
        callers keep working.
        """

        params = self._listing_params(kind, category, limit, cursor)
        payload = self._client.request(
            "GET", PATHS["marketplace_listings"], params=params
        )
        return [
            MarketplaceListing.from_payload(item)
            for item in _pagination.page_items(payload)
            if isinstance(item, Mapping)
        ]

    def list_listings_page(
        self,
        *,
        kind: Optional[str] = None,
        category: Optional[str] = None,
        limit: Optional[int] = None,
        cursor: Optional[str] = None,
    ) -> Tuple[List[MarketplaceListing], Optional[str]]:
        """One page plus its continuation token.

        Returns ``(listings, next_cursor)``. ``next_cursor`` is ``None`` on
        the last page. Pass it back as ``cursor`` to get the next one.
        """

        params = self._listing_params(kind, category, limit, cursor)
        payload = self._client.request(
            "GET", PATHS["marketplace_listings"], params=params
        )
        listings = [
            MarketplaceListing.from_payload(item)
            for item in _pagination.page_items(payload)
            if isinstance(item, Mapping)
        ]
        return listings, _pagination.page_cursor(payload)

    def create_listing(self, listing: Mapping[str, Any]) -> MarketplaceListing:
        """``POST /api/marketplace/listings`` -- publish a listing (201).

        The contract publishes no request schema for this operation, so the
        mapping is forwarded unchanged. Field names come from the Exchange
        documentation, not from this SDK.
        """

        body = _shared.selection_body(selection=listing, name="listing")
        return self._client.request_model(
            MarketplaceListing, "POST", PATHS["marketplace_listings"], json_body=body
        )

    def install(
        self, listing_id: str, *, options: Optional[Mapping[str, Any]] = None
    ) -> Any:
        """``POST /api/marketplace/listings/{listing_id}/install``.

        Answers 403 ``SUBSCRIPTION_REQUIRED`` while the commercial gate is
        closed; that is an entitlement decision, not a client error.
        """

        path = PATHS["marketplace_install"].format(
            listing_id=_shared.path_segment(listing_id, "listing_id")
        )
        return self._client.request(
            "POST", path, json_body=dict(options) if options else None
        )


class DocumentsResource(_Resource):
    """Document intake into Atlas memory."""

    def ingest(
        self,
        *,
        content: Optional[str] = None,
        url: Optional[str] = None,
        title: Optional[str] = None,
        workspace_id: Optional[str] = None,
        project_id: Optional[str] = None,
        extra: Optional[Mapping[str, Any]] = None,
    ) -> DocumentIngestReceipt:
        """``POST /api/documents/ingest`` -- queue intake (202).

        Pass exactly one of ``content=`` or ``url=``. A 202 means queued, not
        ingested: poll the surface that owns the result rather than assuming
        the document is retrievable when this returns.
        """

        body = _shared.documents_ingest_body(
            content=content,
            url=url,
            title=title,
            workspace_id=workspace_id,
            project_id=project_id,
            extra=extra,
        )
        return self._client.request_model(
            DocumentIngestReceipt, "POST", PATHS["documents_ingest"], json_body=body
        )


class MediaResource(_Resource):
    """Media upload initiation."""

    def init_upload(
        self,
        descriptor: Mapping[str, Any],
        *,
        idempotency_key: Optional[str] = None,
    ) -> Any:
        """``POST /api/media/uploads/init`` -- begin an upload.

        Returns the gateway's private media runtime DTO, forwarded unchanged:
        the contract documents the response as an exact DTO without a named
        schema, so modelling it here would be inventing field names.

        ``idempotency_key`` is sent as ``Idempotency-Key``. The gateway
        honours that header on its upload path; the published contract does
        not yet define idempotency for this operation, so treat it as
        belt-and-braces, not as a guarantee.
        """

        body = _shared.selection_body(selection=descriptor, name="descriptor")
        return self._client.request(
            "POST",
            PATHS["media_uploads_init"],
            json_body=body,
            idempotency_key=idempotency_key,
        )


class WorkspacesResource(_Resource):
    """Per-workspace agent and memory selection."""

    def select_agent(self, workspace_id: str, selection: Mapping[str, Any]) -> Any:
        """``POST /api/workspaces/{workspace_id}/agent-selection``."""

        path = PATHS["workspace_agent_selection"].format(
            workspace_id=_shared.path_segment(workspace_id, "workspace_id")
        )
        return self._client.request(
            "POST", path, json_body=_shared.selection_body(selection=selection)
        )

    def select_memory(self, workspace_id: str, selection: Mapping[str, Any]) -> Any:
        """``POST /api/workspaces/{workspace_id}/memory-selection``.

        Selects which Atlas memory the workspace reads and writes. It changes
        which memory authority answers, and never bypasses Atlas.
        """

        path = PATHS["workspace_memory_selection"].format(
            workspace_id=_shared.path_segment(workspace_id, "workspace_id")
        )
        return self._client.request(
            "POST", path, json_body=_shared.selection_body(selection=selection)
        )


class DevAgentResource(_Resource):
    """The Developer Agent Gateway, ``/api/dev/agent/``.

    Distinct from Atlas memory: per the gateway's own refusal text, this
    surface "does not require" an Atlas entitlement, so a key with memory
    scopes but no active entitlement can still run a turn here.
    """

    def models(self) -> Any:
        """``GET /api/dev/agent/models`` -- models this turn may route to.

        Forwarded unchanged: the published 200 declares no schema properties,
        so naming fields here would be inventing them.
        """

        return self._client.request("GET", PATHS["dev_agent_models"])

    def turn(
        self,
        body: Mapping[str, Any],
        *,
        idempotency_key: Optional[str] = None,
        request_id: Optional[str] = None,
        strict_sequence: bool = True,
    ) -> AgentStream:
        """``POST /api/dev/agent/turn`` -- one governed turn, as SSE.

        Returns an :class:`AgentStream`, which is **not** a
        :class:`ChatStream`: this route answers ``text/event-stream`` while
        ``/api/chat/stream`` answers ``application/x-ndjson``. The two
        framings cannot share a reader.

        ``body`` is forwarded as given. The published request body is
        ``required`` and declares no properties, so there is no shape to
        validate against and inventing one would reject payloads the gateway
        accepts.

        **No resume.** Unlike the chat stream this route does not accept
        ``Last-Event-ID``, so an interrupted turn is re-run, not resumed.

        ``idempotency_key`` maps to the ``Idempotency-Key`` header the contract
        declares as optional on this operation -- the only way to make a retry
        safe here, given there is no resume.
        """

        return self._client.stream_sse(
            PATHS["dev_agent_turn"],
            json_body=body,
            idempotency_key=idempotency_key,
            request_id=request_id,
            strict_sequence=strict_sequence,
        )


class DeveloperResource(_Resource):
    """Developer-tier introspection endpoints."""

    def mcp_test_catalog(self) -> Any:
        """``GET /api/developer/mcp-test/catalog``.

        The MCP browser-testing allowlist **and this credential's scopes** --
        the one published route that answers "what is my key allowed to do".
        Forwarded unchanged; the published 200 declares no schema properties.
        """

        return self._client.request("GET", PATHS["developer_mcp_test_catalog"])
