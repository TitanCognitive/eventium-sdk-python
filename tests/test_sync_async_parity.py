"""The async client must be the sync client with ``await``, and nothing else.

Two parallel implementations drift. This compares the whole namespace tree --
attribute names, method names, and every method's signature -- so a method
added, removed or renamed on one side fails here instead of being discovered
by a user.
"""

from __future__ import annotations

import inspect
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
        # Each async-only return type must be rewritten to its sync twin.
        # AsyncAgentStream was missed when dev_agent landed, and the symptom
        # was this gate failing on dev_agent.turn -- a real signal from an
        # incomplete instrument, not a real parity break.
        normalised = str(async_methods[name])
        for async_name, sync_name in (
            ("AsyncChatStream", "ChatStream"),
            ("AsyncAgentStream", "AgentStream"),
        ):
            normalised = normalised.replace(async_name, sync_name)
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


def test_namespace_count_is_pinned_here_and_nowhere_else():
    """14 since the Developer Agent Gateway landed: +dev_agent, +developer.

    Renamed from ``test_namespace_count_is_the_documented_twelve``, which
    named a document that does not exist: grepping src/, docs/ and
    README.md for "twelve" or "12 namespace" returns nothing. The number
    was pinned only here, so the old name pointed a future reader at
    documentation they would never find. Pinning it is still right -- it
    makes adding a namespace deliberate -- but the name should say that is
    what it is.
    """

    assert len(NAMESPACES) == 14
