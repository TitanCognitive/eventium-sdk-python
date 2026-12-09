"""Pagination helpers, including the honest absence of cursor paging."""

from __future__ import annotations

import pytest

from eventium import _pagination


def test_collection_is_read_whatever_the_gateway_named_it():
    for key in ("items", "data", "results", "threads", "scopes", "deliveries", "listings"):
        assert _pagination.page_items({key: [1, 2]}) == [1, 2]


def test_a_bare_array_response_is_accepted():
    assert _pagination.page_items([1, 2, 3]) == [1, 2, 3]


def test_a_page_with_no_recognised_collection_is_empty_not_an_error():
    assert _pagination.page_items({"meta": {"total": 0}}) == []
    assert _pagination.page_items(None) == []
    assert _pagination.page_items("nonsense") == []


def test_precedence_prefers_the_generic_key():
    # A response carrying both is ambiguous; "items" is the documented one.
    assert _pagination.page_items({"items": [1], "threads": [2, 3]}) == [1]


def test_exactly_which_operations_return_a_cursor():
    """This test used to assert that NONE did, and that expired silently.

    It was named `test_no_published_operation_returns_a_cursor_today` and was
    "the assertion that justifies not shipping an auto-paginator". It did its
    job: refreshing an 8-day-stale contract pin made it fail, because
    `GET /api/marketplace/listings` now declares a `MarketplaceListingPage`
    whose properties include `next_cursor`.

    🔴 The defect it exposed is the dangerous direction. `list_listings()`
    made ONE request and discarded the cursor, so it returned the FIRST PAGE
    of a paginated collection with a 200 and nothing to indicate the rest
    existed -- silently fewer results, indistinguishable from a complete
    answer. It now follows the cursor via `_pagination.collect`.

    Rewritten as an inventory rather than an absence, because "none" is a
    claim that expires the moment the gateway adds one, and the useful
    question now is *which*.
    """

    import eventium

    contract = eventium.contract_snapshot()

    # STRUCTURAL, not a substring scan. The first version of this check asked
    # `key in str(contract["paths"])` and reported {"cursor", "next",
    # "next_cursor"} -- because "next" and "cursor" are both SUBSTRINGS of
    # "next_cursor". A substring cannot distinguish a key from a fragment of
    # another key, so the scan invented two paginated spellings that do not
    # exist. Walking for real property and parameter NAMES is the only way to
    # answer "which keys are present".
    found = set()

    def walk(node) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "properties" and isinstance(value, dict):
                    found.update(set(value) & set(_pagination.CURSOR_KEYS))
                if key == "name" and value in _pagination.CURSOR_KEYS:
                    found.add(value)
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(contract)
    assert found == {"next_cursor", "cursor"}, (
        "the set of cursor spellings in the contract changed. A NEW one means "
        "another operation paginates and its resource method must follow it; "
        "page_cursor already reads every spelling in CURSOR_KEYS, so the risk "
        "is a resource method that ignores the token, not the parser. Found: "
        "%s" % sorted(found)
    )


def test_the_paginated_resource_method_actually_FOLLOWS_the_cursor():
    """The assertion the inventory above cannot make.

    Knowing the contract returns a cursor says nothing about whether the
    client uses it, and reading one page is exactly the bug that shipped. This
    drives a fake client through two pages and requires both.
    """

    from eventium.resources import _sync

    pages = [
        {"listings": [{"id": "a"}], "next_cursor": "c1"},
        {"listings": [{"id": "b"}]},
    ]
    calls: list = []

    class FakeClient:
        def request(self, method, path, *, params=None, **kwargs):
            calls.append(params)
            return pages[len(calls) - 1]

    listings = _sync.MarketplaceResource(FakeClient()).list_listings()
    assert len(calls) == 2, (
        "one request means the cursor was discarded and the caller silently "
        "received page one of %d" % len(pages)
    )
    assert calls[1] == {"cursor": "c1"}, "the second request must carry the token"
    assert [item.id for item in listings] == ["a", "b"]


def test_limit_is_the_only_paging_parameter_in_the_contract():
    import eventium

    contract = eventium.contract_snapshot()
    paging_params = set()
    for path, item in contract["paths"].items():
        for method, operation in item.items():
            if method not in {"get", "post", "patch", "delete"}:
                continue
            for parameter in operation.get("parameters") or []:
                name = (parameter or {}).get("name")
                if name in {"limit", "offset", "page", "cursor", "per_page"}:
                    paging_params.add((path, name))
    # Was exactly {("/api/webhooks/deliveries", "limit")} until the contract
    # pin was refreshed on 2026-11-29. Marketplace listings gained BOTH
    # `limit` and `cursor`.
    #
    # Worth recording precisely, because it corrects a claim made elsewhere:
    # the pin refresh was described as "additive only" on the evidence that no
    # pinned PATH had disappeared. True of paths -- and the parameters of an
    # EXISTING operation changed too. "Additive" was measured on the path set
    # and read as a statement about the whole contract.
    assert paging_params == {
        ("/api/webhooks/deliveries", "limit"),
        ("/api/marketplace/listings", "limit"),
        ("/api/marketplace/listings", "cursor"),
    }


def test_cursor_is_found_at_the_top_level():
    assert _pagination.page_cursor({"next_cursor": "abc"}) == "abc"


def test_cursor_is_found_in_a_nested_pagination_object():
    assert _pagination.page_cursor({"pagination": {"next": "abc"}}) == "abc"
    assert _pagination.page_cursor({"meta": {"next_page_token": "abc"}}) == "abc"


def test_absent_or_blank_cursor_reads_as_no_more_pages():
    assert _pagination.page_cursor({}) is None
    assert _pagination.page_cursor({"next_cursor": ""}) is None
    assert _pagination.page_cursor({"next_cursor": 7}) is None


def test_collect_returns_one_page_when_there_is_no_cursor():
    calls = []

    def fetch(cursor):
        calls.append(cursor)
        return {"items": [1, 2]}

    assert _pagination.collect(fetch) == [1, 2]
    assert calls == [None]


def test_collect_follows_a_cursor_when_one_appears():
    pages = {
        None: {"items": [1], "next_cursor": "c2"},
        "c2": {"items": [2], "next_cursor": "c3"},
        "c3": {"items": [3]},
    }
    seen = []

    def fetch(cursor):
        seen.append(cursor)
        return pages[cursor]

    assert _pagination.collect(fetch) == [1, 2, 3]
    assert seen == [None, "c2", "c3"]


def test_collect_stops_on_a_repeated_cursor():
    # A server that always returns the same cursor would otherwise accumulate
    # the same page until memory ran out.
    def fetch(_cursor):
        return {"items": [1], "next_cursor": "same"}

    assert _pagination.collect(fetch) == [1, 1]


def test_collect_is_bounded_by_max_pages():
    counter = {"n": 0}

    def fetch(_cursor):
        counter["n"] += 1
        return {"items": [counter["n"]], "next_cursor": "c{}".format(counter["n"])}

    assert len(_pagination.collect(fetch, max_pages=5)) == 5


def test_collect_rejects_a_nonsensical_bound():
    with pytest.raises(ValueError, match="max_pages"):
        _pagination.collect(lambda _c: {}, max_pages=0)


def test_iterate_yields_a_pages_items():
    assert list(_pagination.iterate({"items": [1, 2]})) == [1, 2]


# -- SDK-DEFECT-01 -----------------------------------------------------------


def _contract_collection_keys():
    """Every array-valued property of a 2xx response in the pinned contract.

    Derived, not transcribed. A hand-kept list is exactly what failed: it
    omitted ``keys`` and nobody noticed, because the fixture that would have
    caught it had been written to the same wrong shape.
    """

    import eventium

    contract = eventium.contract_snapshot()
    schemas = contract.get("components", {}).get("schemas", {})

    def resolve(schema, depth=0):
        # Depth-bounded: a $ref cycle in the document must fail this test by
        # giving up, not by exhausting the stack.
        if not isinstance(schema, dict) or depth > 8:
            return schema
        ref = schema.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/components/schemas/"):
            return resolve(schemas.get(ref.rsplit("/", 1)[1], {}), depth + 1)
        return schema

    names = set()
    for operations in contract.get("paths", {}).values():
        for operation in operations.values():
            if not isinstance(operation, dict):
                continue
            for status, response in (operation.get("responses") or {}).items():
                if not str(status).startswith("2"):
                    continue
                for media in ((response or {}).get("content") or {}).values():
                    schema = resolve((media or {}).get("schema") or {})
                    if not isinstance(schema, dict):
                        continue
                    for name, prop in (schema.get("properties") or {}).items():
                        if resolve(prop).get("type") == "array":
                            names.add(name)
    return names


def test_the_contract_still_declares_collections_to_find():
    # Guards the guard: if the extraction above silently stops matching the
    # document's shape, the test below would pass vacuously.
    found = _contract_collection_keys()
    assert len(found) >= 5, found
    assert "keys" in found


def test_every_contract_collection_key_is_recognised():
    missing = sorted(_contract_collection_keys() - set(_pagination.COLLECTION_KEYS))
    assert not missing, (
        f"the contract returns {missing} but page_items does not look there, "
        f"so those operations return an empty collection from a successful "
        f"response (this is SDK-DEFECT-01, which was exactly 'keys')"
    )


def test_the_api_keys_collection_is_read():
    # The specific regression. GET /api/api-keys returns {"keys": [...]}.
    payload = {"keys": [{"id": "k1"}, {"id": "k2"}]}
    assert _pagination.page_items(payload) == [{"id": "k1"}, {"id": "k2"}]


def test_an_empty_keys_collection_is_still_empty():
    assert _pagination.page_items({"keys": []}) == []


def test_a_non_list_keys_value_is_not_mistaken_for_a_collection():
    # "keys" is an ordinary English word; a scalar or object under it is not a
    # page, and must not be coerced into one.
    assert _pagination.page_items({"keys": 7}) == []
    assert _pagination.page_items({"keys": {"a": 1}}) == []
    assert _pagination.page_items({"keys": None}) == []


def test_keys_has_the_lowest_precedence():
    # Appended, not inserted: a response carrying both resolves as it did
    # before this key existed.
    assert _pagination.page_items({"items": [1], "keys": [2, 3]}) == [1]
    assert _pagination.page_items({"listings": [1], "keys": [2, 3]}) == [1]
