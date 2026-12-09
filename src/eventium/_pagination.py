"""Pagination helpers, scoped to what the contract actually offers.

As of contract version ``2026-08-11`` **no published Eventium operation
returns a pagination cursor.** The only paging control in the whole document
is ``limit`` on ``GET /api/webhooks/deliveries``. Several responses are
described as a "page" -- ``GET /api/chat/threads``, ``GET /api/me/scopes``,
``GET /api/marketplace/listings`` -- but they return the whole collection and
no continuation token.

So this module deliberately does *not* ship an auto-paginating iterator that
pretends to follow cursors. It ships two things:

* :func:`page_items`, which reads the collection out of a page response
  whatever the gateway named it; and
* :func:`collect`, which follows a continuation token **if one appears**, and
  otherwise returns the single page it was given.

:func:`collect` exists so that the day the gateway starts returning a cursor,
callers who used it get paging without an SDK change -- and callers reading
this docstring today are told the truth about what they have.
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
    # Appended 2026-11-29 when an 8-day-stale contract pin was refreshed.
    # `models` belongs to the newly published GET /api/dev/agent/models;
    # `api_key_scopes` belongs to an operation that was published all along,
    # so the pin -- not the gateway -- is why it was missing. Both were
    # SDK-DEFECT-01 recurrences: a successful response whose collection the
    # client could not find, returning [] from good data.
    "api_key_scopes",
    "models",
)

#: Keys that would carry a continuation token.
#:
#: This said "None is currently emitted" until 2026-11-29. It is no longer
#: true: `GET /api/marketplace/listings` declares a `MarketplaceListingPage`
#: whose properties include `next_cursor`. The comment was accurate when
#: written and became wrong without any change to this file -- which is why
#: `test_pagination` derives its expectations from the pinned contract rather
#: than from this list.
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
    decoded page. With today's contract it is called exactly once.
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
