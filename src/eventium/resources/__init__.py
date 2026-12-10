"""Resource namespaces attached to a client.

The namespace layout is defined once, in :data:`NAMESPACES`, and both client
flavours are wired from it. That is why ``client.chat.threads.create`` exists
on the synchronous and asynchronous clients with the same spelling: there is
one list of names, not two.
"""

from __future__ import annotations

from typing import Any, Dict, Tuple, Type

from . import _async, _shared, _sync

__all__ = [
    "NAMESPACES",
    "build_sync_namespaces",
    "build_async_namespaces",
    "_shared",
]

#: ``attribute name -> (sync class, async class)``.
NAMESPACES: Dict[str, Tuple[Type[Any], Type[Any]]] = {
    "health": (_sync.HealthResource, _async.AsyncHealthResource),
    "platform": (_sync.PlatformResource, _async.AsyncPlatformResource),
    "me": (_sync.MeResource, _async.AsyncMeResource),
    "api_keys": (_sync.ApiKeysResource, _async.AsyncApiKeysResource),
    "webhooks": (_sync.WebhooksResource, _async.AsyncWebhooksResource),
    "chat": (_sync.ChatResource, _async.AsyncChatResource),
    "mcp": (_sync.McpResource, _async.AsyncMcpResource),
    "skills": (_sync.SkillsResource, _async.AsyncSkillsResource),
    "marketplace": (_sync.MarketplaceResource, _async.AsyncMarketplaceResource),
    "documents": (_sync.DocumentsResource, _async.AsyncDocumentsResource),
    "media": (_sync.MediaResource, _async.AsyncMediaResource),
    "workspaces": (_sync.WorkspacesResource, _async.AsyncWorkspacesResource),
    "dev_agent": (_sync.DevAgentResource, _async.AsyncDevAgentResource),
    "developer": (_sync.DeveloperResource, _async.AsyncDeveloperResource),
}


def build_sync_namespaces(client: Any) -> None:
    for attribute, (sync_cls, _async_cls) in NAMESPACES.items():
        setattr(client, attribute, sync_cls(client))


def build_async_namespaces(client: Any) -> None:
    for attribute, (_sync_cls, async_cls) in NAMESPACES.items():
        setattr(client, attribute, async_cls(client))
