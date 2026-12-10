# Using Eventium's hosted MCP server from Python

MCP (Model Context Protocol) is a **separate protocol** from the Eventium REST
API. This SDK does not reimplement it, and that is deliberate: MCP already has
a maintained Python implementation, and a second one inside a REST client would
be a worse copy with its own bugs.

## The two things that are easy to confuse

| | What it is | How you use it |
|---|---|---|
| `client.mcp.tools.*` | The **REST gateway's catalogue view** of hosted MCP tools — list, install, invoke-over-REST. Three published REST operations. | `eventium` (this package) |
| `mcp.eventium.ai/mcp` | The **hosted MCP server**, speaking the MCP protocol. | an MCP client, such as the `mcp` package |

`client.mcp.tools.invoke()` is a REST façade. It is useful for a one-off
invocation from a script. It is not an MCP session, so it gives you no tool
discovery handshake, no notifications and no sampling.

## Finding the endpoint

Read it from the gateway rather than hard-coding it, so a redeployment cannot
leave your integration pointed at the wrong host:

```python
from eventium import Eventium

with Eventium() as client:
    config = client.platform.config()
    mcp_url = config.mcp_url          # https://mcp.eventium.ai/mcp
    mcp_hub_url = config.mcp_hub_url  # https://mcp.eventium.ai/mcp-hub
```

`GET /api/public-config` is unauthenticated, so this works before you have a
credential.

## Connecting an MCP client

Install the optional extra, which pulls in the official `mcp` package and
nothing else:

```bash
pip install "eventium[mcp]"
```

```python
import asyncio

from eventium import Eventium
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


async def main() -> None:
    with Eventium() as client:
        mcp_url = client.platform.config().mcp_url
        api_key = client.options.api_key

    # The hosted server authenticates with the same API key the REST gateway
    # uses, in the same header.
    headers = {"X-Api-Key": api_key}

    async with streamablehttp_client(mcp_url, headers=headers) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            for tool in tools.tools:
                print(tool.name, "-", tool.description)


asyncio.run(main())
```

This SDK gives you the endpoint and the credential; the MCP client gives you
the protocol. That is the whole of the integration, which is why there is no
`eventium.mcp.connect()`.

## Current platform limitation — read this before debugging a 401

**The hosted MCP developer lane rejects every API key, for every identity, in
the current deployment.** It is not a problem with your key or your client.

`public.mcp_user_roles` holds **0 rows**. The gateway's
`get_atlas_authorization_admin` requires an active `mcp_role` of `developer`
or `admin`, so `_verify_registered_mcp_key` returns `None` for every
credential. No API route writes that table — only migrations and tests — so it
cannot be fixed from the client side or by creating another key.

Granting MCP developer authority is an owner-side decision about who holds it,
not a repair. It is tracked as platform dependency **PD-2** in
[`API-SUPPORT-MATRIX.md`](API-SUPPORT-MATRIX.md).

Until it is granted:

- `client.platform.config()` still reports the endpoint correctly;
- `client.mcp.tools.list()` reflects what the **REST** gateway exposes;
- an MCP protocol session will answer 401 regardless of the key.

The honest test for whether this has changed is to attempt a session and read
the response — not to infer readiness from the gateway being reachable.
Eventium's own MCP status page conflates those two, which is a known
documentation defect on the platform side rather than a signal to trust.

## Which one should you use?

- **Building an agent or an LLM integration?** Use MCP. Eventium is a hosted
  MCP server, so your existing MCP client needs no Eventium-specific library
  at all.
- **Building a backend service, a CI job, a webhook receiver?** Use this SDK
  and the REST API. It is a request/response surface with typed models and
  structured errors, which is what service code wants.
- **Both?** That is normal. They authenticate with the same API key.
