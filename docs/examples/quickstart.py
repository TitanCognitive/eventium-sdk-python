"""Quickstart: authenticate, confirm the credential, read the gateway state.

Run it directly::

    pip install eventium
    export EVENTIUM_API_KEY=evk_...
    python quickstart.py

Every example in this directory exposes ``run(client)`` so the test suite can
execute it. ``tests/test_examples.py`` runs all of them, which is why the
published examples cannot drift from the library.
"""

from __future__ import annotations

import os

from eventium import AuthenticationError, Eventium


def run(client: Eventium) -> dict:
    # /api/health is unauthenticated: it answers even when a key is wrong,
    # which makes it the right first call when something is not working.
    health = client.health.check()
    print("gateway healthy:", health.healthy, "build:", health.commit_sha)

    if not client.is_authenticated:
        print("no credential configured; only public operations are available")
        return {"healthy": health.healthy, "authenticated": False, "scopes": 0}

    # One cheap authenticated call. False means a genuine 401; anything else
    # raises, so an outage is never reported as a bad key.
    if not client.verify_credential():
        raise AuthenticationError(
            "the configured Eventium API key was rejected",
            status_code=401,
            code="INVALID_API_KEY",
        )

    scopes = client.me.scopes()
    print("addressable scopes:", len(scopes))
    for scope in scopes:
        print("  -", scope.kind, scope.id, scope.name)

    return {
        "healthy": health.healthy,
        "authenticated": True,
        "scopes": len(scopes),
    }


def main() -> None:
    # The constructor reads EVENTIUM_API_KEY when api_key is omitted; passing
    # it explicitly here only to make the source of the credential obvious.
    with Eventium(api_key=os.environ.get("EVENTIUM_API_KEY")) as client:
        run(client)


if __name__ == "__main__":
    main()
