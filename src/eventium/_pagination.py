"""Pagination helpers, scoped to what the contract actually offers.

As of contract version ``2026-12-10.1`` exactly one published Eventium
operation returns a pagination cursor: ``GET /api/marketplace/listings`` carries
``next_cursor``. ``limit`` is a paging control on it and on
``GET /api/webhooks/deliveries``. Other "page"-shaped responses --
``GET /api/chat/threads``, ``GET /api/me/scopes`` -- return the whole collection
with no continuation token. (The 37/42 re-pin added the ``marketplace/listings``
cursor; earlier contract versions had none at all.)

So this module deliberately does *not* ship an auto-paginating iterator that
pretends every collection follows cursors. It ships two things:

* :func:`page_items`, which reads the collection out of a page response
  whatever the gateway named it; and
* :func:`collect`, which follows a continuation token **if one appears**, and
  otherwise returns the single page it was given.

:func:`collect` follows the cursor ``marketplace/listings`` returns, and any
the gateway adds to another operation later, without an SDK change -- and
callers reading this docstring today are told the truth about what they have.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Sequence

__all__ = ["page_items", "page_cursor", "collect", "iterate"]

#: Keys the gateway has used for a page's collection, in precedence order.
#:
#: New keys are **appended**, never inserted: precedence is observable
#: behaviour for a response that carries two of them, so inserting one would
#: silently change which collection an existing caller receives.
#:
#: ``keys`` was missing until 2026-11-12 (SDK-DEFECT-01), which made
#: ``api_keys.list()`` return ``[]`` from a perfectly good response. The guard
#: against a repeat is not vigilance but
#: ``test_pagination.test_every_contract_collection_key_is_recognised``, which
#: derives the required set from the pinned contract instead of trusting this
#: list to be complete.
COLLECTION_KEYS = (
    "items",
    "data",
    "results",
    "threads",
    "scopes",
    "tools",
    "skills",
    "endpoints",
    "deliveries",
    "events",
    "listings",
    "keys",
    # Added 2026-12-02 with the 37/42 re-pin, and NOT by inspection: the
    # contract-derived guard test_every_contract_collection_key_is_recognised
    # failed the moment the two operations below were wrapped, naming this
    # as a recurrence of SDK-DEFECT-01. Without these two entries
    # developer.mcp_test_catalog() and dev_agent.models() each return [] from
    # a perfectly good 200 -- the exact shape of the original defect.
    "api_key_scopes",  # DeveloperMcpTestCatalog.api_key_scopes
    # Added 2026-12-10 with the 2026-12-09.3 re-pin, by the same contract-derived
    # guard. CapabilityDocumentV1 grew these two, so GET /api/me/capabilities
    # returned [] from a 200.
    #
    # THIS GAP SHIPPED. eventium 0.1.1 on PyPI was published as a clean successor
    # and carries it: _pagination.py has zero occurrences of access_overlays, the
    # only hit in the artifact being the contract embed. It was verified for
    # DISCLOSURE -- terms, version, embedded contract -- and not for this fix,
    # because the fix had been applied to TypeScript by hand and generalised. Four
    # published artifacts, three recognised the keys, python did not, and the one
    # that differed was the one nobody re-measured.
    "access_overlays",  # CapabilityDocumentV1.access_overlays
    "privileged_grants",  # CapabilityDocumentV1.privileged_grants
    "models",          # GET /api/dev/agent/models -> {"models": [...]}
)

#: Keys that would carry a continuation token.
#:
#: One IS now emitted, as of the 37/42 re-pin: the success schema of
#: ``GET /api/marketplace/listings`` is ``MarketplaceListingPage``, which
#: declares ``next_cursor``. This list stopped being hypothetical on
#: 2026-12-02; the comment that said otherwise is kept in history as a
#: reminder that a docstring asserting a contract-wide fact goes stale
#: without the contract changing under this file's own eyes.
CURSOR_KEYS = ("next_cursor", "next", "cursor", "next_page_token")

#: A hard ceiling on :func:`collect`, so a server that always returns a cursor
#: cannot turn one call into an unbounded loop.
MAX_PAGES = 100


def page_items(payload: Any) -> List[Any]:
    """Return a page response's collection, or ``[]``.

    A bare JSON array is accepted too: ``GET /api/skills`` is documented as an
    open object, and a list-shaped response is the obvious alternative.
    """

    if isinstance(payload, list):
        return list(payload)
    if not isinstance(payload, Mapping):
        return []
    for key in COLLECTION_KEYS:
        value = payload.get(key)
        if isinstance(value, list):
            return list(value)
    return []


def page_cursor(payload: Any) -> Optional[str]:
    """Return a page's continuation token if it carries one.

    Looks inside a ``pagination``/``meta`` sub-object as well as at the top
    level, because both conventions are common and neither is currently in
    use -- guessing only one would make this silently wrong later.
    """

    if not isinstance(payload, Mapping):
        return None
    sources: Sequence[Mapping[str, Any]] = [payload]
    for nested in ("pagination", "meta", "page"):
        value = payload.get(nested)
        if isinstance(value, Mapping):
            sources = list(sources) + [value]
    for source in sources:
        for key in CURSOR_KEYS:
            token = source.get(key)
            if isinstance(token, str) and token:
                return token
    return None


def collect(
    fetch: Callable[[Optional[str]], Any],
    *,
    max_pages: int = MAX_PAGES,
) -> List[Any]:
    """Read every item across pages, following a cursor if one is returned.

    ``fetch`` takes a cursor (``None`` for the first call) and returns the
    decoded page. It is no longer called exactly once: as of the 37/42
    re-pin ``GET /api/marketplace/listings`` returns ``next_cursor``, so
    this loop became reachable in production rather than defensive.
    """

    if max_pages < 1:
        raise ValueError("max_pages must be >= 1")
    items: List[Any] = []
    cursor: Optional[str] = None
    seen: Dict[str, bool] = {}
    for _ in range(max_pages):
        payload = fetch(cursor)
        items.extend(page_items(payload))
        cursor = page_cursor(payload)
        if not cursor or cursor in seen:
            # A repeated cursor means the server is looping; stop rather than
            # accumulate the same page until memory runs out.
            break
        seen[cursor] = True
    return items


def iterate(payload: Any) -> Iterator[Any]:
    """Iterate one page's items without materialising a second list."""

    return iter(page_items(payload))
