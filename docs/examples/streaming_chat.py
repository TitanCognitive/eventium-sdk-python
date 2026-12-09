"""Streaming a chat turn, including evidence events and cancellation.

``POST /api/chat/stream`` answers NDJSON -- one ``eventium.chat.event.v1``
object per line -- so the useful unit is the event, not the final string.
Atlas reports what it grounded the answer on through ``atlas.evidence`` and
``atlas.no_evidence`` events, which is the part a client that only concatenates
text throws away.
"""

from __future__ import annotations

import os
from typing import Dict, List

from eventium import Eventium, StreamError


def run(client: Eventium) -> dict:
    answer: List[str] = []
    evidence: List[Dict[str, object]] = []
    grounded = None

    # The context manager matters: leaving the block closes the HTTP response,
    # which is how a turn is cancelled from the client side.
    with client.chat.stream(message="What do you know about project Helios?") as stream:
        try:
            for event in stream:
                if event.type == "request.accepted":
                    print("accepted, request_id:", event.request_id)
                elif event.type == "atlas.evidence":
                    evidence.append(event.data)
                    grounded = True
                elif event.type == "atlas.no_evidence":
                    # An honest "I have nothing stored about this" is a real
                    # answer, and is not an error.
                    grounded = False
                elif event.type == "response.delta":
                    answer.append(event.text)
                    print(event.text, end="", flush=True)
                elif event.type == "approval.required":
                    # A governed action needs a decision before it runs. The
                    # stream stays open; approval happens on the product
                    # surface, not through this SDK.
                    print("\n[approval required]", event.data.get("approval"))
                elif event.type == "done":
                    print()
        except StreamError as exc:
            # A 200 status does not mean the turn finished. STREAM_TRUNCATED
            # is resumable; an upstream error may or may not be.
            print("\nstream failed:", exc.code, "retryable:", exc.retryable)
            if exc.code == "STREAM_TRUNCATED":
                print("resume with last_event_id =", stream.last_event_id)
            raise

    return {
        "text": "".join(answer),
        "evidence_count": len(evidence),
        "grounded": grounded,
        "completed": stream.completed,
    }


def resume(client: Eventium, *, message: str, last_event_id: str) -> str:
    """Resume an interrupted stream instead of re-running the whole turn."""

    with client.chat.stream(message=message, last_event_id=last_event_id) as stream:
        return stream.text()


def stop_early(client: Eventium, *, message: str, max_chars: int = 40) -> str:
    """Cancel from the client side once enough text has arrived."""

    collected = ""
    with client.chat.stream(message=message) as stream:
        for event in stream:
            collected += event.text
            if len(collected) >= max_chars:
                break  # closing the stream on exit cancels the turn
    # completed is False here, and that is the honest reading of a partial
    # answer -- it was not finished, it was stopped.
    assert stream.completed is False
    return collected


def main() -> None:
    with Eventium(api_key=os.environ.get("EVENTIUM_API_KEY")) as client:
        run(client)


if __name__ == "__main__":
    main()
