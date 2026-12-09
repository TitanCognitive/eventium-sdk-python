"""Project and workspace discovery, and what the credential may do there.

Eventium's published contract has no ``/projects`` collection. The addressable
contexts a credential can act in -- workspaces, projects, channels -- come
from ``GET /api/me/scopes``, and the permissions inside one come from
``GET /api/me/capabilities``.

So the pattern is: list scopes, pick one, read its capability document, and
branch on that rather than on a guess about what the key can do.
"""

from __future__ import annotations

import os
from typing import Optional

from eventium import Eventium, NotFoundError, Scope, ServiceUnavailableError


def pick_workspace(client: Eventium) -> Optional[Scope]:
    """The first workspace scope this credential can address, if any."""

    for scope in client.me.scopes():
        if scope.kind == "workspace":
            return scope
    return None


def run(client: Eventium) -> dict:
    scopes = client.me.scopes()
    print("scopes:", [(s.kind, s.name) for s in scopes])

    workspace = pick_workspace(client)
    if workspace is None:
        print("this credential addresses no workspace")
        return {"workspace": None, "capabilities": 0}

    try:
        document = client.me.capabilities(workspace_id=workspace.id)
    except NotFoundError:
        # 404 here means the scope is unknown or not owned by this credential
        # -- an authorization boundary, not a missing feature.
        print("workspace", workspace.id, "is not available to this credential")
        return {"workspace": workspace.id, "capabilities": 0}
    except ServiceUnavailableError:
        # The entitlement authority fails closed. An empty capability set is
        # NOT the right fallback: it would read as "no access" when the truth
        # is "unknown".
        print("entitlement authority unavailable; capabilities are unknown, not empty")
        raise

    granted = sorted(name for name in document.capabilities if document.allows(name))
    print("granted capabilities:", granted)
    print("may use Apex workspace:", document.allows("apex_workspace"))

    return {"workspace": workspace.id, "capabilities": len(granted)}


def main() -> None:
    with Eventium(api_key=os.environ.get("EVENTIUM_API_KEY")) as client:
        run(client)


if __name__ == "__main__":
    main()
