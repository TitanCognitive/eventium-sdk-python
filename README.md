# Eventium Python SDK

The official Python client for the [Eventium API](https://api.eventium.ai).

```bash
pip install eventium
```

```python
import os
from eventium import Eventium

client = Eventium(api_key=os.environ["EVENTIUM_API_KEY"])

for scope in client.me.scopes():
    print(scope.kind, scope.id, scope.name)
```

Requires Python 3.9 or newer. The only runtime dependency is
[`httpx`](https://www.python-httpx.org/).

---

## What this library covers

Every method maps to one operation in the **published Eventium developer
contract** — the document the gateway serves at
`https://api.eventium.ai/api/openapi.json`, generated from the running
service. This release implements all 39 published operations that are
reachable with a server-to-server credential.

Operations the platform implements but does not publish are **not** wrapped.
That is a deliberate boundary, not an omission: an undocumented route has no
compatibility guarantee, and an SDK that called one would break its users on a
deployment they could not see. [`docs/API-SUPPORT-MATRIX.md`](docs/API-SUPPORT-MATRIX.md)
records every API family — Nova, Orion, Forge, Apex, Pilot, Aurora, Exchange,
Atlas, agents, memory, projects, webhooks — with its status and the evidence
behind it.

| Namespace | Operations |
|---|---|
| `client.health` | `check()`, `dependencies()` |
| `client.platform` | `config()` |
| `client.me` | `scopes()`, `capabilities()` |
| `client.api_keys` | `list()`, `create()`, `delete()` |
| `client.webhooks` | `event_types()`, `deliveries()`, `send_test()` |
| `client.webhooks.endpoints` | `list()`, `create()`, `update()`, `delete()` |
| `client.chat` | `stream()` |
| `client.chat.threads` | `list()`, `create()` |
| `client.mcp.tools` | `list()`, `install()`, `invoke()` |
| `client.skills` | `list()`, `install()` |
| `client.marketplace` | `list_listings()`, `create_listing()`, `install()` |
| `client.documents` | `ingest()` |
| `client.media` | `init_upload()` |
| `client.workspaces` | `select_agent()`, `select_memory()` |

## Authentication

Two credentials exist, for two different purposes.

| Credential | How to pass it | Use for |
|---|---|---|
| **API key** | `Eventium(api_key=...)` or `EVENTIUM_API_KEY` | Server-to-server integrations. Sent as `X-Api-Key`. |
| **Bearer token** | `Eventium(bearer_token=...)` or `EVENTIUM_BEARER_TOKEN` | A caller that already holds a user session token. |

Pass one, never both — the gateway accepts one credential per request, and
sending two makes "which one authorised this call" unanswerable from the
client side, so the constructor refuses it.

Create and revoke API keys in the
[API keys console](https://api.eventium.ai/keys), or with
`client.api_keys.create(name=...)`.

```python
client = Eventium()                     # reads EVENTIUM_API_KEY
if not client.verify_credential():      # one cheap call; False means 401
    raise SystemExit("key rejected")
```

`verify_credential()` returns `False` only for a genuine 401. Any other
failure is raised, because "the gateway is down" and "your key is wrong" are
different answers, and collapsing them is how a service ends up telling a
user to rotate a key that was fine.

### Project and scope discovery

The published contract has **no `/projects` collection**. The addressable
contexts a credential may act in — workspaces, projects, channels — come from
`client.me.scopes()`, and what it may do in one comes from
`client.me.capabilities(workspace_id=...)`.

```python
scopes = client.me.scopes()
workspace = next(s for s in scopes if s.kind == "workspace")
caps = client.me.capabilities(workspace_id=workspace.id)
print(caps.allows("apex_workspace"))
```

A `/v1/projects` route does exist on the gateway and answers `401` rather
than `405`, so it is registered — but it is not in the published contract, so
this SDK does not call it. See the support matrix for the open contract
request.

## Errors

Every failure is a typed exception. Branch on `exc.code`, never on
`exc.message`.

```python
from eventium import (
    AuthenticationError, PermissionDeniedError,
    RateLimitError, ServiceUnavailableError, APIStatusError,
)

try:
    client.documents.ingest(content="...")
except AuthenticationError:
    ...                                  # 401: credential missing or invalid
except PermissionDeniedError as exc:
    print(exc.code, exc.capability)      # 403: scope, membership or plan
except RateLimitError as exc:
    print(exc.retry_after)               # 429: the server's own wait
except ServiceUnavailableError as exc:
    if exc.retryable_stated and exc.retryable:
        ...                              # the server says a replay is safe
except APIStatusError as exc:
    print(exc.status_code, exc.code, exc.request_id)
```

`exc.retryable` is the server's own `retryable` flag when the response carried
the canonical `eventium.error.v1` envelope, and the SDK's judgement from the
status code otherwise. `exc.retryable_stated` tells you which of the two you
are looking at — a distinction that matters, because Eventium uses `503` for
fail-closed dependency gates as well as for ordinary unavailability, so a
`503` is not automatically transient.

`exc.request_id` is what Eventium support needs to find your call.

## Timeouts and retries

```python
from eventium import Eventium, Timeout, RetryPolicy

client = Eventium(
    timeout=Timeout(connect=5.0, read=120.0),
    retry=RetryPolicy(max_retries=4, initial_backoff=0.5, max_backoff=10.0),
)
```

Defaults: connect 10s, read 60s, write 30s, pool 10s; two retries with
exponential backoff and full jitter, honouring `Retry-After`.

A **non-idempotent** request is retried only when the server said
`retryable: true`, or when you supplied an `idempotency_key`. A `503` on a
bare `POST` is *not* replayed: it may already have been applied, and a silent
duplicate is worse than an error you can see.

## Streaming chat

`POST /api/chat/stream` answers NDJSON — one `eventium.chat.event.v1` object
per line — not Server-Sent Events.

```python
with client.chat.stream(message="What do you know about project Helios?") as stream:
    for event in stream:
        if event.type == "atlas.evidence":
            print("[evidence]", event.data.get("source"))
        print(event.text, end="", flush=True)

print("\ncomplete:", stream.completed)
```

Leaving the `with` block closes the connection, which is how a turn is
cancelled from the client side. An `error` event raises `StreamError`, and a
stream that ends without its terminal `done` event raises `StreamError` too —
a 200 status is not evidence that a turn finished. Pass
`last_event_id=stream.last_event_id` to resume rather than re-run.

## Async

```python
import asyncio
from eventium import AsyncEventium

async def main():
    async with AsyncEventium() as client:
        print((await client.me.scopes()).items)

        async with await client.chat.stream(message="Hello") as stream:
            async for event in stream:
                print(event.text, end="")

asyncio.run(main())
```

The async client has the same namespaces, method names, arguments, models and
exceptions. A test compares both trees and fails if either gains or loses a
method.

## Logging and secrets

Nothing in this library ever logs a credential. Request logging is at `DEBUG`
on the `eventium` logger and passes every header and body through an
allow-list redactor, and `repr()` of a client, its options or a created API
key masks the secret:

```python
import logging
logging.getLogger("eventium").setLevel(logging.DEBUG)
```

Other security defaults, each enforced rather than documented:

- a credential is never sent over plaintext `http://` to anything but
  localhost — the constructor raises instead;
- redirects are not followed by default, and **never** followed across
  origins while holding a credential;
- a credential passed through `default_headers` is refused, because it would
  bypass both of the above;
- a plaintext `http://` webhook destination outside localhost is refused, as
  deliveries carry tenant data and a signature.

## MCP

Eventium is also a hosted MCP server. MCP is a **separate protocol** from this
REST API, and this SDK does not reimplement it. Use an MCP client with the
endpoint from `client.platform.config().mcp_url`. See [`docs/MCP.md`](docs/MCP.md).

`client.mcp.tools.*` is the REST gateway's catalogue view, which is a
different thing from an MCP session.

## Contract pinning and drift

The contract this release was built against ships inside the wheel:

```python
import eventium
eventium.contract_version()     # '2026-12-10.1'
eventium.contract_snapshot()    # the full OpenAPI document
```

`python scripts/check_contract_drift.py` compares the pinned copy against the
live document and reports added, removed or changed operations. It exits `0`
for no drift, `1` for additive drift, `2` for a breaking change.

## Development

```bash
pip install -e ".[dev]"
pytest -m "not live"            # offline suite; no network
mypy src/eventium
ruff check .
python -m build
```

`pytest -m live` runs the bounded live checks against the real gateway; they
are deselected by default and skip themselves when no credential is present.

## Changelog and support

Release notes are in [CHANGELOG.md](CHANGELOG.md), which ships in the source
distribution. Each entry records both the package version and the contract
version it was built against.

Report a problem, including a security issue, through
<https://www.eventium.ai/contact>. Include the SDK version, the contract
version and the `request_id` from any error.

## License

Apache-2.0, Copyright 2026 Titan Virtual Corp. See [LICENSE](LICENSE).
