"""Configuring timeouts and retries, and making a POST safely replayable.

Defaults suit a request/response call: connect 10s, read 60s, two retries with
exponential backoff and full jitter. A long-running chat stream wants a longer
read budget and usually *fewer* retries, because replaying a turn costs the
user a second generation.
"""

from __future__ import annotations

import os
import uuid

from eventium import Eventium, RetryPolicy, Timeout


def build_interactive_client() -> Eventium:
    """Short budgets: a user is waiting, so failing fast beats retrying."""

    return Eventium(
        timeout=Timeout(connect=3.0, read=10.0, write=10.0, pool=3.0),
        retry=RetryPolicy(max_retries=1, initial_backoff=0.25, max_backoff=1.0),
    )


def build_streaming_client() -> Eventium:
    """A long read budget for a stream, and no retry of a whole turn."""

    return Eventium(
        timeout=Timeout(connect=5.0, read=300.0, write=30.0, pool=5.0),
        retry=RetryPolicy(max_retries=0),
    )


def build_batch_client() -> Eventium:
    """Patient, for a background job where throughput beats latency."""

    return Eventium(
        timeout=Timeout(connect=10.0, read=120.0),
        retry=RetryPolicy(max_retries=5, initial_backoff=1.0, max_backoff=30.0),
    )


def run(client: Eventium) -> dict:
    # A POST is not replayed on a bare 503, because it may already have been
    # applied. Supplying an idempotency key is how a caller opts in to the
    # replay being safe.
    key = str(uuid.uuid4())
    result = client.media.init_upload(
        {"filename": "report.pdf", "content_type": "application/pdf"},
        idempotency_key=key,
    )
    print("upload initiated with idempotency key", key)

    # Thread creation is naturally idempotent: client_thread_id is stored as
    # the thread's source_id, so re-sending the same value returns the
    # existing thread rather than creating a second one.
    thread_id = str(uuid.uuid4())
    first = client.chat.threads.create(client_thread_id=thread_id, title="Weekly digest")
    again = client.chat.threads.create(client_thread_id=thread_id, title="Weekly digest")
    print("same thread returned:", first.id == again.id)

    return {"upload": bool(result), "idempotent_thread": first.id == again.id}


def main() -> None:
    with Eventium(api_key=os.environ.get("EVENTIUM_API_KEY")) as client:
        print(run(client))


if __name__ == "__main__":
    main()
