"""Registering a webhook endpoint, sending a test delivery, inspecting results.

The full lifecycle: read the catalogue, register a destination, trigger a real
signed test delivery, read the delivery record, then clean up.

**Signature verification is not in this SDK**, and that is deliberate. The
published contract does not define the signing header, the algorithm or how
the secret is distributed, and a verifier written against a guess would either
reject valid deliveries or accept forged ones. See ``docs/API-SUPPORT-MATRIX.md``
contract dependency CD-6. Until that is published, verify on the receiver using
whatever the Eventium webhook documentation specifies at the time.
"""

from __future__ import annotations

import os
from typing import List

from eventium import Eventium


def run(client: Eventium, *, receiver_url: str = "https://example.test/eventium-hook") -> dict:
    catalogue = client.webhooks.event_types()
    available: List[str] = [t.type for t in catalogue if t.type]
    print("subscribable events:", available)

    # Subscribe to something that exists. Asking for an unknown event type is
    # a 400, and guessing a name is how an integration ships broken.
    wanted = [name for name in ("chat.completed", "webhook.test") if name in available]
    if not wanted:
        wanted = available[:1]
    if not wanted:
        print("the catalogue is empty; nothing to subscribe to")
        return {"registered": False, "deliveries": 0}

    endpoint = client.webhooks.endpoints.create(
        url=receiver_url,
        events=wanted,
        description="SDK example endpoint",
    )
    print("registered endpoint:", endpoint.id, "->", endpoint.url)

    try:
        # A real signed delivery from the gateway, which is the only way to
        # test a receiver's verification against a genuine payload.
        result = client.webhooks.send_test(
            event_type="webhook.test", data={"hello": "world"}, endpoint_id=endpoint.id
        )
        print("test queued:", result.queued)

        deliveries = client.webhooks.deliveries(limit=10)
        for delivery in deliveries:
            print(
                "  delivery",
                delivery.id,
                delivery.event_type,
                delivery.status,
                "http",
                delivery.response_status,
            )

        # Deactivate rather than hard-delete: the soft form is reversible and
        # the contract offers no way back from the hard one.
        client.webhooks.endpoints.update(endpoint.id, active=False)
        return {"registered": True, "deliveries": len(deliveries)}
    finally:
        client.webhooks.endpoints.delete(endpoint.id)
        print("cleaned up endpoint:", endpoint.id)


def main() -> None:
    with Eventium(api_key=os.environ.get("EVENTIUM_API_KEY")) as client:
        run(client, receiver_url=os.environ.get("RECEIVER_URL", "https://example.test/hook"))


if __name__ == "__main__":
    main()
