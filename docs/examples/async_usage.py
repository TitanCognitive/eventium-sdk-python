"""The asynchronous client, including concurrent calls and streaming.

The async surface is the sync surface with ``await``: same namespaces, same
arguments, same models, same exceptions. The one shape worth noting is
``chat.stream``, which is awaited to *open* the stream and then iterated with
``async for``.
"""

from __future__ import annotations

import asyncio
import os
from typing import Dict

from eventium import AsyncEventium


async def run(client: AsyncEventium) -> Dict[str, object]:
    # Independent reads go out together rather than one after another. This
    # is the main reason to reach for the async client at all.
    health, config, scopes = await asyncio.gather(
        client.health.check(),
        client.platform.config(),
        client.me.scopes(),
    )
    print("healthy:", health.healthy, "| mcp:", config.mcp_url, "| scopes:", len(scopes))

    stream = await client.chat.stream(message="Summarise project Helios in one line.")
    text = ""
    async with stream:
        async for event in stream:
            text += event.text

    return {
        "healthy": health.healthy,
        "mcp_url": config.mcp_url,
        "scopes": len(scopes),
        "answer": text,
        "completed": stream.completed,
    }


async def bounded_fan_out(client: AsyncEventium, messages: list, *, limit: int = 4) -> list:
    """Run several turns with a concurrency ceiling.

    The ceiling is the point: an unbounded ``gather`` over a large list opens
    as many streams as there are messages, which is how a client hits its own
    rate limit and reports it as an Eventium problem.
    """

    semaphore = asyncio.Semaphore(limit)

    async def one(message: str) -> str:
        async with semaphore:
            stream = await client.chat.stream(message=message)
            async with stream:
                return await stream.text()

    return await asyncio.gather(*(one(message) for message in messages))


async def main() -> None:
    async with AsyncEventium(api_key=os.environ.get("EVENTIUM_API_KEY")) as client:
        print(await run(client))


if __name__ == "__main__":
    asyncio.run(main())
