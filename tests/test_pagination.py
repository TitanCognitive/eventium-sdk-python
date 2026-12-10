"""Pagination helpers, including the honest absence of cursor paging."""

from __future__ import annotations

import inspect

import pytest

from eventium import _pagination


def _cursor_returning_paths():
    """Paths whose 2xx schema declares one of ``CURSOR_KEYS``.

    Derived from the pinned contract, resolving ``$ref`` -- the cursor on
    the marketplace page lives in ``components/schemas``, so a check that
    only read inline schemas would find nothing and pass.
    """

    import eventium

    contract = eventium.contract_snapshot()
    schemas = (contract.get('components') or {}).get('schemas') or {}

    def resolve(schema, depth=0):
        if not isinstance(schema, dict) or depth > 6:
            return schema if isinstance(schema, dict) else {}
        ref = schema.get('$ref')
        if isinstance(ref, str) and ref.startswith('#/components/schemas/'):
            return resolve(schemas.get(ref.rsplit('/', 1)[1], {}), depth + 1)
        return schema

    found = set()
    for path, item in (contract.get('paths') or {}).items():
        for operation in item.values():
            if not isinstance(operation, dict):
                continue
            for status, response in (operation.get('responses') or {}).items():
                if not str(status).startswith('2'):
                    continue
                for media in ((response or {}).get('content') or {}).values():
                    schema = resolve((media or {}).get('schema') or {})
                    props = (schema.get('properties') or {})
                    if any(k in props for k in _pagination.CURSOR_KEYS):
                        found.add(path)
    return found


def test_collection_is_read_whatever_the_gateway_named_it():
    for key in ("items", "data", "results", "threads", "scopes", "deliveries", "listings"):
        assert _pagination.page_items({key: [1, 2]}) == [1, 2]


def test_a_bare_array_response_is_accepted():
    assert _pagination.page_items([1, 2, 3]) == [1, 2, 3]


def test_a_page_with_no_recognised_collection_is_empty_not_an_error():
    """FAIL-SOFT IS A DECISION, AND IT IS THE ONE THAT MAKES SDK-DEFECT-01 SILENT.

    This test has no requirement behind it. Nothing in the contract says an
    unrecognised payload shape must read as an empty collection rather than
    raise. If that choice turned out to be wrong, this test would have to be
    DELETED rather than changed -- which is the tell that it encodes a decision,
    so the decision's reasoning belongs here where someone can argue with it.

    **The reasoning for it:** a gateway that adds a field, or an endpoint
    returning a shape this SDK has not seen, should not crash a caller's loop.
    Returning ``[]`` degrades a response the client cannot interpret into "no
    items", which is almost always what the caller would have done anyway.

    **The cost, which is not hypothetical:** ``page_items`` returning ``[]``
    instead of raising is exactly why SDK-DEFECT-01 was invisible. ``keys`` was
    missing from ``COLLECTION_KEYS`` until 2026-11-12 and ``api_keys.list()``
    returned ``[]`` from a perfectly good 200 -- indistinguishable from an
    account with no keys. Had this function raised on a mapping with no
    recognised collection, that defect would have been a loud error on the first
    call. It recurred on 2026-12-02 with ``api_key_scopes`` and ``models``, and
    the guards in THREE languages caught it independently.

    **So the compensating control is not this behaviour, it is
    ``test_every_contract_collection_key_is_recognised``**, which derives the
    required key set from the pinned contract instead of trusting
    ``COLLECTION_KEYS`` to be complete. Fail-soft is only defensible while that
    derivation exists. If it is ever weakened to a hand-maintained list, this
    decision should be revisited, because then nothing catches the gap.

    The ``None`` and ``"nonsense"`` cases are a different matter and are not a
    decision: those are type defences, and raising a ``TypeError`` from inside a
    pagination helper would be a worse diagnostic than an empty page.
    """

    assert _pagination.page_items({"meta": {"total": 0}}) == []
    assert _pagination.page_items(None) == []
    assert _pagination.page_items("nonsense") == []


def test_precedence_prefers_the_generic_key():
    # A response carrying both is ambiguous; "items" is the documented one.
    assert _pagination.page_items({"items": [1], "threads": [2, 3]}) == [1]


#: Operations whose success schema carries a continuation token, and the
#: method that must therefore accept ``cursor``. Pinned deliberately: if the
#: contract grows another one, the derivation below stops matching this map
#: and the gate fails, which forces a decision instead of silently leaving a
#: new paginated operation stuck on page one.
CURSOR_OPERATIONS = {
    "/api/marketplace/listings": ("marketplace", "list_listings"),
}


def test_the_contract_declares_a_cursor_operation_to_find():
    """Guards the guard. Without this the test below passes vacuously if the
    derivation stops matching the document's shape."""

    assert _cursor_returning_paths(), (
        "no cursor-returning operation found at all; either the contract "
        "changed shape or the derivation is broken -- and in that state the "
        "test below proves nothing"
    )


def test_every_cursor_returning_operation_has_a_method_that_accepts_cursor():
    """The replacement for test_no_published_operation_returns_a_cursor_today.

    That test asserted no published operation returned a cursor. It was TRUE
    at contract 34/39 and the re-pin to 37/42 falsified it: the success schema
    of ``GET /api/marketplace/listings`` is now ``MarketplaceListingPage``,
    carrying ``next_cursor``. Its comment said that if a cursor ever appeared
    "the pagination story needs revisiting" -- so the test did its job, and
    this is the revisit.

    Deleting it would have left the SDK able to fetch page one of a paginated
    operation and no further, silently, from a 200. So the premise is replaced
    with the property the old test was protecting: anything the contract
    paginates must be reachable past its first page.
    """

    import eventium

    derived = _cursor_returning_paths()
    assert derived == set(CURSOR_OPERATIONS), {
        "in the contract but not wrapped for paging": sorted(
            derived - set(CURSOR_OPERATIONS)
        ),
        "wrapped but no longer paginated": sorted(
            set(CURSOR_OPERATIONS) - derived
        ),
    }

    sync_client = eventium.Eventium(api_key="evk_x")
    async_client = eventium.AsyncEventium(api_key="evk_x")
    try:
        for path, (namespace, method) in CURSOR_OPERATIONS.items():
            for client, label in ((sync_client, "sync"), (async_client, "async")):
                fn = getattr(getattr(client, namespace), method)
                params = inspect.signature(fn).parameters
                assert "cursor" in params, (
                    "%s %s.%s() cannot reach page two of %s"
                    % (label, namespace, method, path)
                )
    finally:
        sync_client.close()


def test_every_paging_parameter_in_the_contract_is_accounted_for():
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
    # MEASURED at 37/42. /api/marketplace/listings gained limit AND cursor in
    # this re-pin; before it, deliveries.limit really was the only one, which
    # is why this test was named for it.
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
    """ANOTHER DECISION, AND IT STOPPED BEING INERT ON 2026-12-02.

    Absent means "no more pages" and that is not a decision -- it is the only
    available reading. The other two arms are decisions:

      * ``{"next_cursor": ""}`` -- a BLANK cursor read as the end of the
        collection. A blank string is not a false value; it is equally
        consistent with a server bug that emits an empty token, and this
        reading makes that bug silently TRUNCATE a result set rather than
        surface.
      * ``{"next_cursor": 7}`` -- a WRONG-TYPED cursor, same reasoning, same
        failure mode.

    **Why it was safe when written and is not any more.** This file's own
    sibling test used to assert that no published operation returned a cursor
    at all, so both arms were unreachable and the decision cost nothing. The
    37/42 re-pin gave ``GET /api/marketplace/listings`` a
    ``MarketplaceListingPage`` success schema carrying ``next_cursor``, so
    there is now a live operation whose pagination these two arms can silently
    end early. A truncated listing looks like a complete one.

    **The reasoning for keeping it anyway:** the alternative -- raising, or
    treating a blank token as a cursor and re-requesting -- is worse. Passing
    ``""`` back as ``cursor`` would either loop or error at the gateway, and
    ``collect`` already bounds a looping server with ``MAX_PAGES`` and a
    repeated-cursor check. Degrading to "last page" is the only arm that fails
    without amplifying.

    **What would change the answer:** evidence that the gateway ever emits a
    blank or non-string ``next_cursor``. That is an observation nobody has
    made, because until today no operation emitted the field at all. If it is
    ever seen, this reading should become a logged warning rather than a silent
    end, since a truncated collection reported as complete is the kind of wrong
    answer a caller cannot detect.
    """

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


def test_the_media_init_response_has_no_schema_to_assert_against():
    """A DOCUMENTED GAP WITH A TRIPWIRE, not a passing test about nothing.

    ``POST /api/media/uploads/init`` is the one published operation whose
    response would carry a storage URL. Its entire published 200 is::

        {"200": {"description": "Exact private media runtime DTO"}}

    No schema. No properties. So a contract-DERIVED guard -- the mechanism that
    caught SDK-DEFECT-01 three times independently in three languages on
    2026-12-02, with none of the three tests knowing about the others -- is
    **structurally incapable** of covering this operation. There is nothing to
    derive from.

    WHAT THE TESTS THAT DO EXIST ACTUALLY ESTABLISH. The surface is exercised at
    roughly six sites across Python and TypeScript, and every one serves the
    fixture ``{"upload_id": "u1"}``. That fixture was invented, because there is
    no schema to build a realistic one from, and it carries no URL -- so none of
    those tests *could* detect a storage URL in the response. Fixtures elsewhere
    in these same suites carry URL-shaped values dozens of times, so URL-free
    here is a CHOICE rather than a limitation of the harness.

    That is the dangerous shape, not an empty one: six green tests mean anyone
    auditing "do we cover media upload?" finds six tests and stops. A gap with
    plausible-looking cases in it is harder to find than an empty gap.

    WHY THIS TEST DOES NOT JUST ADD THE ASSERTION. Asserting that the response's
    URL field is not a bucket URL would require inventing the field name, and a
    fixture built from a guess certifies the guess. The fix belongs upstream: the
    contract needs a response schema. Until it has one, this is honest about
    being a gap.

    WHAT MAKES IT A TRIPWIRE RATHER THAN A COMMENT. It FAILS the moment the
    contract gains a response schema for this operation, because at that point
    the gap becomes closable and silence about it stops being honest. That is
    the "inert decision becomes live through a change nowhere near it" shape:
    without this, a future schema would arrive and nothing would prompt anyone
    to write the assertion it finally makes possible.
    """

    import eventium

    operation = eventium.contract_snapshot()["paths"]["/api/media/uploads/init"]["post"]
    response = (operation.get("responses") or {}).get("200") or {}
    content = response.get("content") or {}

    assert not content, (
        "GOOD NEWS, AND THIS TEST IS NOW THE THING TO FIX: "
        "/api/media/uploads/init has gained a published response schema (%s). "
        "A contract-derived assertion is now possible, so write it: check "
        "whether the response carries a URL field and, if so, assert the SDK "
        "does not hand a caller a direct private-storage URL. Then delete this "
        "test. Served-media storage leakage currently has ONE case in the "
        "734-case programme, attached to a surface with no media field, and the "
        "API's two presigned-URL guards are both upload-direction -- so this is "
        "the cheapest of three layers to fix." % sorted(content)
    )
