"""Eventium -- the official Python client for the Eventium API.

::

    import os
    from eventium import Eventium

    client = Eventium(api_key=os.environ["EVENTIUM_API_KEY"])

    for scope in client.me.scopes():
        print(scope.kind, scope.id, scope.name)

Every method on this client maps to an operation in the **published Eventium
developer contract** at ``https://api.eventium.ai/api/openapi.json``. A
pinned copy of the contract this release was built against ships inside the
package, and :func:`contract_snapshot` returns it.

Operations that the platform implements but does not publish are deliberately
absent. ``docs/API-SUPPORT-MATRIX.md`` lists every API family with its support
status and the evidence behind it, so "this SDK cannot do X" is always
answerable with a reason rather than a shrug.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

from ._base import ClientOptions, RetryPolicy, Timeout
from ._client import AsyncEventium, Eventium
from ._errors import (
    APIConnectionError,
    APIResponseValidationError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    ConflictError,
    EventiumConfigError,
    EventiumError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
    ServerError,
    ServiceUnavailableError,
    StreamError,
    UnexpectedRedirectError,
    UnprocessableEntityError,
)
from ._models import (
    ApiKey,
    CapabilityDocument,
    ChatEvent,
    CreatedApiKey,
    DependencyHealth,
    DocumentIngestReceipt,
    Health,
    MarketplaceListing,
    McpTool,
    McpToolList,
    Model,
    PublicConfig,
    Scope,
    ScopeList,
    Thread,
    ThreadList,
    WebhookDelivery,
    WebhookEndpoint,
    WebhookEventType,
    WebhookTestResult,
)
from ._streaming import AsyncChatStream, ChatStream
from ._version import __version__

__all__ = [
    "__version__",
    "Eventium",
    "AsyncEventium",
    "ClientOptions",
    "RetryPolicy",
    "Timeout",
    # errors
    "EventiumError",
    "EventiumConfigError",
    "APIConnectionError",
    "APITimeoutError",
    "APIResponseValidationError",
    "APIStatusError",
    "BadRequestError",
    "AuthenticationError",
    "PermissionDeniedError",
    "NotFoundError",
    "ConflictError",
    "UnprocessableEntityError",
    "UnexpectedRedirectError",
    "RateLimitError",
    "ServerError",
    "ServiceUnavailableError",
    "StreamError",
    # models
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
    # streams
    "ChatStream",
    "AsyncChatStream",
    # contract
    "contract_snapshot",
    "contract_version",
    "CONTRACT_PATH",
]

#: The pinned OpenAPI document this release was built and tested against.
CONTRACT_PATH = Path(__file__).with_name("contract") / "openapi.json"


def contract_snapshot() -> Dict[str, Any]:
    """Return the pinned contract document as a dict.

    Shipped in the wheel so a client can state which contract it implements
    without reaching the network -- and so a drift check can compare the
    pinned copy against the live one. See ``scripts/check_contract_drift.py``.
    """

    with CONTRACT_PATH.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def contract_version() -> str:
    """The ``info.version`` of the pinned contract, e.g. ``"2026-12-10.1"``."""

    return str(contract_snapshot().get("info", {}).get("version", ""))
