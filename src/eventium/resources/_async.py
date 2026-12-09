"""Asynchronous resource namespaces.

A deliberate mirror of :mod:`eventium.resources._sync`: same class names
minus the ``Async`` prefix, same method names, same arguments, same models,
same validation -- which is shared with the synchronous side through
:mod:`eventium.resources._shared` rather than written twice.

``tests/test_sync_async_parity.py`` compares the two namespace trees and
fails if either gains or loses a method, or if a signature diverges. Parity
by test rather than by code generation keeps every method's docstring and
type hints readable at the point of use.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional

from .. import _pagination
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
from .._streaming import AsyncChatStream
from .._sse import AsyncAgentStream
from . import _shared
from ._shared import PATHS

__all__ = [
    "AsyncHealthResource",
    "AsyncPlatformResource",
    "AsyncMeResource",
    "AsyncApiKeysResource",
    "AsyncWebhooksResource",
    "AsyncChatResource",
    "AsyncMcpResource",
    "AsyncSkillsResource",
    "AsyncMarketplaceResource",
    "AsyncDocumentsResource",
    "AsyncMediaResource",
    "AsyncWorkspacesResource",
]


class _AsyncResource:
    def __init__(self, client: Any) -> None:
        self._client = client

    def __repr__(self) -> str:  # pragma: no cover - formatting only
        return f"<{type(self).__name__}>"


class AsyncHealthResource(_AsyncResource):
    """Gateway liveness. Both operations are unauthenticated."""

    async def check(self) -> Health:
        """``GET /api/health`` -- gateway liveness and deployed commit."""

        return await self._client.request_model(Health, "GET", PATHS["health"])

    async def dependencies(self) -> DependencyHealth:
        """``GET /api/health/deps`` -- per-dependency health."""

        return await self._client.request_model(
            DependencyHealth, "GET", PATHS["health_deps"]
        )


class AsyncPlatformResource(_AsyncResource):
    """Unauthenticated service metadata."""

    async def config(self) -> PublicConfig:
        """``GET /api/public-config`` -- feature flags and service URLs."""

        return await self._client.request_model(
            PublicConfig, "GET", PATHS["public_config"]
        )


class AsyncMeResource(_AsyncResource):
    """The calling identity: what it can reach, and what it may do there."""

    async def scopes(self) -> ScopeList:
        """``GET /api/me/scopes`` -- the contexts this credential can address."""

        return await self._client.request_model(ScopeList, "GET", PATHS["me_scopes"])

    async def capabilities(
        self, *, workspace_id: Optional[str] = None
    ) -> CapabilityDocument:
        """``GET /api/me/capabilities`` -- one CapabilityDocumentV1."""

        params: Dict[str, Any] = {}
        if workspace_id is not None:
            params["workspace_id"] = _shared.require_text(workspace_id, "workspace_id")
        return await self._client.request_model(
            CapabilityDocument, "GET", PATHS["me_capabilities"], params=params
        )


class AsyncApiKeysResource(_AsyncResource):
    """Manage the credentials this identity uses for server-to-server calls."""

    async def list(self) -> List[ApiKey]:
        """``GET /api/api-keys`` -- metadata for every key. No secrets."""

        payload = await self._client.request("GET", PATHS["api_keys"])
        return [
            ApiKey.from_payload(item)
            for item in _pagination.page_items(payload)
            if isinstance(item, Mapping)
        ]

    async def create(
        self,
        *,
        name: str,
        scopes: Optional[Iterable[str]] = None,
        extra: Optional[Mapping[str, Any]] = None,
    ) -> CreatedApiKey:
        """``POST /api/api-keys`` -- mint a key. The secret is returned once."""

        body = _shared.api_key_create_body(name=name, scopes=scopes, extra=extra)
        return await self._client.request_model(
            CreatedApiKey, "POST", PATHS["api_keys"], json_body=body
        )

    async def delete(self, key_id: str) -> Any:
        """``DELETE /api/api-keys/{key_id}`` -- revoke a key immediately."""

        path = PATHS["api_key_item"].format(
            key_id=_shared.path_segment(key_id, "key_id")
        )
        return await self._client.request("DELETE", path)


class AsyncWebhookEndpointsResource(_AsyncResource):
    """Delivery destinations."""

    async def list(self) -> List[WebhookEndpoint]:
        """``GET /api/webhooks/endpoints``."""

        payload = await self._client.request("GET", PATHS["webhook_endpoints"])
        return [
            WebhookEndpoint.from_payload(item)
            for item in _pagination.page_items(payload)
            if isinstance(item, Mapping)
        ]

    async def create(
        self,
        *,
        url: str,
        events: Iterable[str],
        description: Optional[str] = None,
        extra: Optional[Mapping[str, Any]] = None,
    ) -> WebhookEndpoint:
        """``POST /api/webhooks/endpoints`` -- register a destination."""

        body = _shared.webhook_endpoint_create_body(
            url=url, events=events, description=description, extra=extra
        )
        return await self._client.request_model(
            WebhookEndpoint, "POST", PATHS["webhook_endpoints"], json_body=body
        )

    async def update(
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
        return await self._client.request_model(
            WebhookEndpoint, "PATCH", path, json_body=body
        )

    async def delete(self, endpoint_id: str, *, hard: bool = False) -> Any:
        """``DELETE /api/webhooks/endpoints/{endpoint_id}``."""

        path = PATHS["webhook_endpoint_item"].format(
            endpoint_id=_shared.path_segment(endpoint_id, "endpoint_id")
        )
        params = {"hard": "true"} if hard else None
        return await self._client.request("DELETE", path, params=params)


class AsyncWebhooksResource(_AsyncResource):
    """Event subscriptions, deliveries and the test emitter."""

    def __init__(self, client: Any) -> None:
        super().__init__(client)
        self.endpoints = AsyncWebhookEndpointsResource(client)

    async def event_types(self) -> List[WebhookEventType]:
        """``GET /api/webhooks/events`` -- the subscribable event catalogue."""

        payload = await self._client.request("GET", PATHS["webhook_events"])
        return [
            WebhookEventType.from_payload(item)
            for item in _pagination.page_items(payload)
        ]

    async def deliveries(self, *, limit: Optional[int] = None) -> List[WebhookDelivery]:
        """``GET /api/webhooks/deliveries`` -- recent delivery attempts."""

        params: Dict[str, Any] = {}
        if limit is not None:
            if int(limit) < 1:
                raise ValueError("limit must be >= 1")
            params["limit"] = int(limit)
        payload = await self._client.request(
            "GET", PATHS["webhook_deliveries"], params=params
        )
        return [
            WebhookDelivery.from_payload(item)
            for item in _pagination.page_items(payload)
            if isinstance(item, Mapping)
        ]

    async def send_test(
        self,
        *,
        event_type: str = "webhook.test",
        data: Optional[Mapping[str, Any]] = None,
        endpoint_id: Optional[str] = None,
    ) -> WebhookTestResult:
        """``POST /api/webhooks/test`` -- queue a test delivery."""

        body = _shared.webhook_test_body(
            event_type=event_type, data=data, endpoint_id=endpoint_id
        )
        return await self._client.request_model(
            WebhookTestResult, "POST", PATHS["webhook_test"], json_body=body
        )


class AsyncChatThreadsResource(_AsyncResource):
    """Conversation threads."""

    async def list(self) -> ThreadList:
        """``GET /api/chat/threads`` -- threads owned by this identity."""

        return await self._client.request_model(
            ThreadList, "GET", PATHS["chat_threads"]
        )

    async def create(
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
        """``POST /api/chat/threads`` -- create a thread (201)."""

        body = _shared.thread_create_body(
            mode=mode,
            client_thread_id=client_thread_id,
            title=title,
            workspace_id=workspace_id,
            project_id=project_id,
            channel_id=channel_id,
            extra=extra,
        )
        return await self._client.request_model(
            Thread, "POST", PATHS["chat_threads"], json_body=body
        )


class AsyncChatResource(_AsyncResource):
    """Atlas-backed chat: threads, and the streamed turn."""

    def __init__(self, client: Any) -> None:
        super().__init__(client)
        self.threads = AsyncChatThreadsResource(client)

    async def stream(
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
    ) -> AsyncChatStream:
        """``POST /api/chat/stream`` -- run a turn, streaming NDJSON events.

        ::

            async with await client.chat.stream(message="Hello") as stream:
                async for event in stream:
                    print(event.text, end="")
        """

        body = _shared.chat_stream_body(
            message=message,
            thread_id=thread_id,
            workspace_id=workspace_id,
            project_id=project_id,
            channel_id=channel_id,
            extra=extra,
        )
        return await self._client.stream_ndjson(
            PATHS["chat_stream"],
            json_body=body,
            last_event_id=last_event_id,
            request_id=request_id,
        )


class AsyncMcpToolsResource(_AsyncResource):
    """The hosted MCP tool catalogue, as the REST gateway exposes it."""

    async def list(self) -> McpToolList:
        """``GET /api/mcp/tools`` -- tools available to this identity."""

        return await self._client.request_model(McpToolList, "GET", PATHS["mcp_tools"])

    async def install(
        self,
        *,
        tool: str,
        scope: Optional[str] = None,
        extra: Optional[Mapping[str, Any]] = None,
    ) -> Any:
        """``POST /api/mcp/tools/install``."""

        body = _shared.mcp_install_body(tool=tool, scope=scope, extra=extra)
        return await self._client.request(
            "POST", PATHS["mcp_tools_install"], json_body=body
        )

    async def invoke(
        self,
        *,
        tool: str,
        arguments: Optional[Mapping[str, Any]] = None,
        extra: Optional[Mapping[str, Any]] = None,
    ) -> Any:
        """``POST /api/mcp/tools/invoke`` -- invoke a tool over REST."""

        body = _shared.mcp_invoke_body(tool=tool, arguments=arguments, extra=extra)
        return await self._client.request(
            "POST", PATHS["mcp_tools_invoke"], json_body=body
        )


class AsyncMcpResource(_AsyncResource):
    def __init__(self, client: Any) -> None:
        super().__init__(client)
        self.tools = AsyncMcpToolsResource(client)


class AsyncSkillsResource(_AsyncResource):
    """Installable skills."""

    async def list(self) -> Any:
        """``GET /api/skills``. The contract describes an open object."""

        return await self._client.request("GET", PATHS["skills"])

    async def install(
        self,
        *,
        skill: str,
        scope: Optional[str] = None,
        extra: Optional[Mapping[str, Any]] = None,
    ) -> Any:
        """``POST /api/skills/install``."""

        body = _shared.skill_install_body(skill=skill, scope=scope, extra=extra)
        return await self._client.request(
            "POST", PATHS["skills_install"], json_body=body
        )


class AsyncMarketplaceResource(_AsyncResource):
    """Exchange listings: discovery, publication and installation."""

    async def list_listings(
        self,
        *,
        limit: Optional[int] = None,
        cursor: Optional[str] = None,
        max_pages: int = _pagination.MAX_PAGES,
    ) -> List[MarketplaceListing]:
        """``GET /api/marketplace/listings``. See :meth:`MarketplaceResource.list_listings`.

        Follows the cursor: this operation is paginated and reading one page
        returns silently incomplete results.
        """

        items: List[Any] = []
        token: Optional[str] = cursor
        seen: Dict[str, bool] = {}
        for _ in range(max(1, int(max_pages))):
            params: Dict[str, Any] = {}
            if limit is not None:
                params["limit"] = int(limit)
            if token:
                params["cursor"] = token
            payload = await self._client.request(
                "GET", PATHS["marketplace_listings"], params=params or None
            )
            items.extend(_pagination.page_items(payload))
            token = _pagination.page_cursor(payload)
            if not token or token in seen:
                # A repeated cursor means the server is looping.
                break
            seen[token] = True
        return [
            MarketplaceListing.from_payload(item)
            for item in items
            if isinstance(item, Mapping)
        ]

    async def create_listing(self, listing: Mapping[str, Any]) -> MarketplaceListing:
        """``POST /api/marketplace/listings`` -- publish a listing (201)."""

        body = _shared.selection_body(selection=listing, name="listing")
        return await self._client.request_model(
            MarketplaceListing, "POST", PATHS["marketplace_listings"], json_body=body
        )

    async def install(
        self, listing_id: str, *, options: Optional[Mapping[str, Any]] = None
    ) -> Any:
        """``POST /api/marketplace/listings/{listing_id}/install``."""

        path = PATHS["marketplace_install"].format(
            listing_id=_shared.path_segment(listing_id, "listing_id")
        )
        return await self._client.request(
            "POST", path, json_body=dict(options) if options else None
        )


class AsyncDocumentsResource(_AsyncResource):
    """Document intake into Atlas memory."""

    async def ingest(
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

        **Published as a mock**: the gateway validates the payload, stores
        nothing, and synthesizes the identifier. See
        :meth:`DocumentsResource.ingest` for the full note -- kept there rather
        than duplicated, so the two cannot drift apart.
        """

        body = _shared.documents_ingest_body(
            content=content,
            url=url,
            title=title,
            workspace_id=workspace_id,
            project_id=project_id,
            extra=extra,
        )
        return await self._client.request_model(
            DocumentIngestReceipt, "POST", PATHS["documents_ingest"], json_body=body
        )


class AsyncMediaResource(_AsyncResource):
    """Media upload initiation."""

    async def init_upload(
        self,
        descriptor: Mapping[str, Any],
        *,
        idempotency_key: Optional[str] = None,
    ) -> Any:
        """``POST /api/media/uploads/init`` -- begin an upload."""

        body = _shared.selection_body(selection=descriptor, name="descriptor")
        return await self._client.request(
            "POST",
            PATHS["media_uploads_init"],
            json_body=body,
            idempotency_key=idempotency_key,
        )


class AsyncWorkspacesResource(_AsyncResource):
    """Per-workspace agent and memory selection."""

    async def select_agent(
        self, workspace_id: str, selection: Mapping[str, Any]
    ) -> Any:
        """``POST /api/workspaces/{workspace_id}/agent-selection``."""

        path = PATHS["workspace_agent_selection"].format(
            workspace_id=_shared.path_segment(workspace_id, "workspace_id")
        )
        return await self._client.request(
            "POST", path, json_body=_shared.selection_body(selection=selection)
        )

    async def select_memory(
        self, workspace_id: str, selection: Mapping[str, Any]
    ) -> Any:
        """``POST /api/workspaces/{workspace_id}/memory-selection``."""

        path = PATHS["workspace_memory_selection"].format(
            workspace_id=_shared.path_segment(workspace_id, "workspace_id")
        )
        return await self._client.request(
            "POST", path, json_body=_shared.selection_body(selection=selection)
        )


class AsyncDevAgentResource(_AsyncResource):
    """The async Developer Agent Gateway. See :class:`DevAgentResource`."""

    async def models(self) -> Any:
        """``GET /api/dev/agent/models``."""

        return await self._client.request("GET", PATHS["dev_agent_models"])

    async def turn(
        self,
        body: Mapping[str, Any],
        *,
        idempotency_key: Optional[str] = None,
        request_id: Optional[str] = None,
        strict_sequence: bool = True,
    ) -> AsyncAgentStream:
        """``POST /api/dev/agent/turn`` -- one governed turn, as SSE.

        See :meth:`DevAgentResource.turn`; in particular there is no resume on
        this transport, so ``idempotency_key`` is what makes a retry safe.
        """

        return await self._client.stream_sse(
            PATHS["dev_agent_turn"],
            json_body=body,
            idempotency_key=idempotency_key,
            request_id=request_id,
            strict_sequence=strict_sequence,
        )


class AsyncDeveloperResource(_AsyncResource):
    """Async developer-tier introspection. See :class:`DeveloperResource`."""

    async def mcp_test_catalog(self) -> Any:
        """``GET /api/developer/mcp-test/catalog``."""

        return await self._client.request(
            "GET", PATHS["developer_mcp_test_catalog"]
        )
