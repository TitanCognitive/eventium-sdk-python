"""The async client must be the sync client with ``await``, and nothing else.

Two parallel implementations drift. This compares the whole namespace tree --
attribute names, method names, and every method's signature -- so a method
added, removed or renamed on one side fails here instead of being discovered
by a user.
"""

from __future__ import annotations

import inspect
import re
from typing import Any, Dict, List, Tuple

import eventium
from eventium.resources import NAMESPACES


def public_methods(obj: Any) -> Dict[str, inspect.Signature]:
    out: Dict[str, inspect.Signature] = {}
    for name in dir(type(obj)):
        if name.startswith("_"):
            continue
        attribute = getattr(type(obj), name)
        if callable(attribute):
            out[name] = inspect.signature(attribute)
    return out


def sub_namespaces(obj: Any) -> Dict[str, Any]:
    return {
        name: value
        for name, value in vars(obj).items()
        if not name.startswith("_")
    }


def walk(obj: Any, prefix: str) -> List[Tuple[str, inspect.Signature]]:
    found = [
        (f"{prefix}.{name}", signature)
        for name, signature in public_methods(obj).items()
    ]
    for name, child in sub_namespaces(obj).items():
        found.extend(walk(child, f"{prefix}.{name}"))
    return found


def build_pair():
    sync_client = eventium.Eventium(api_key="evk_x")
    async_client = eventium.AsyncEventium(api_key="evk_x")
    return sync_client, async_client


def test_both_clients_expose_the_same_namespaces():
    sync_client, async_client = build_pair()
    expected = set(NAMESPACES)
    assert set(sub_namespaces(sync_client)) == expected
    assert set(sub_namespaces(async_client)) == expected
    sync_client.close()


def test_every_namespace_method_exists_on_both_with_the_same_signature():
    sync_client, async_client = build_pair()
    sync_methods = dict(
        item for name in NAMESPACES for item in walk(getattr(sync_client, name), name)
    )
    async_methods = dict(
        item for name in NAMESPACES for item in walk(getattr(async_client, name), name)
    )

    assert set(sync_methods) == set(async_methods), {
        "sync only": sorted(set(sync_methods) - set(async_methods)),
        "async only": sorted(set(async_methods) - set(sync_methods)),
    }
    for name, signature in sync_methods.items():
        # Normalise the Async* prefix GENERALLY rather than per type.
        #
        # This was `.replace("AsyncChatStream", "ChatStream")` -- one
        # hardcoded pair -- so the SECOND stream type the SDK gained
        # (AgentStream, for the SSE agent turn) failed parity for a naming
        # convention it actually follows. A per-type normalisation turns every
        # new return type into a test edit, and the edit looks like
        # bookkeeping, which is how a real asymmetry would get waved through.
        normalised = re.sub(
            r"\bAsync([A-Z][A-Za-z0-9_]*)", r"\1", str(async_methods[name])
        )
        assert str(signature) == normalised, f"signature mismatch on {name}"
    sync_client.close()


def test_async_namespace_methods_are_coroutines():
    _sync_client, async_client = build_pair()
    for namespace in NAMESPACES:
        root = getattr(async_client, namespace)
        for name, _signature in public_methods(root).items():
            method = getattr(root, name)
            assert inspect.iscoroutinefunction(method), (
                f"{namespace}.{name} on the async client is not awaitable"
            )


def test_sync_namespace_methods_are_not_coroutines():
    sync_client, _async_client = build_pair()
    for namespace in NAMESPACES:
        root = getattr(sync_client, namespace)
        for name, _signature in public_methods(root).items():
            assert not inspect.iscoroutinefunction(getattr(root, name))
    sync_client.close()


def test_both_clients_share_the_transport_level_api():
    shared = {"request", "request_model", "stream_ndjson", "verify_credential"}
    assert shared <= set(public_methods(eventium.Eventium(api_key="evk_x")))
    assert shared <= set(public_methods(eventium.AsyncEventium(api_key="evk_x")))


def test_namespace_count_matches_the_documented_set():
    # 12 until 2026-11-29. Wrapping the three operations an 8-day-stale
    # contract pin had hidden added two namespaces: `dev_agent`
    # (/api/dev/agent/models, /api/dev/agent/turn) and `developer`
    # (/api/developer/mcp-test/catalog).
    assert len(NAMESPACES) == 14
