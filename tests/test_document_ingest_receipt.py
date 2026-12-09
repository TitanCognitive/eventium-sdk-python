"""The ingest receipt must read the identifier the SERVER sends.

`DocumentIngestReceipt` read `data.get("job_id") or data.get("id")`. The
gateway returns `{"status": "queued", "document_id": "doc_<hex>"}`, so
`job_id` was **always None** against the real server and the only identifier
in the response never reached the typed surface.

WHY NO TEST CAUGHT IT. The SDK's own fixture mocks `{"job_id": "j1"}`
(`examples.test.ts:95` on the TypeScript side). Two hand-written sides, each
matching a *belief* about the other, with nothing on the wire between them --
so the reader worked perfectly against the only payload it was ever shown.
Both payloads are asserted below for exactly that reason: a fixture-shaped
test is what hid this.
"""

from __future__ import annotations

import pytest

from eventium._models import DocumentIngestReceipt

#: Verbatim shape of what app.py:14871 returns (ids are synthesized by the
#: handler from uuid4, so the value is illustrative and the KEY is the point).
SERVER_202 = {"status": "queued", "document_id": "doc_0123456789"}

#: What the SDK's own fixtures have always sent it.
FIXTURE_202 = {"job_id": "j1", "status": "queued"}


def test_the_REAL_server_payload_yields_an_identifier():
    """The regression. This returned job_id=None before the fix."""
    receipt = DocumentIngestReceipt.from_payload(SERVER_202)
    assert receipt.document_id == "doc_0123456789"
    assert receipt.job_id == "doc_0123456789", (
        "job_id is the pre-existing public field and must not silently become "
        "None just because the gateway spells the key document_id"
    )
    assert receipt.status == "queued"


def test_the_SDK_fixture_shape_STILL_works():
    """The compatibility arm, so the fix is additive rather than a swap.

    Without this, changing the lookup to `document_id` alone would move the
    None from one payload to the other and look like progress.
    """
    receipt = DocumentIngestReceipt.from_payload(FIXTURE_202)
    assert receipt.job_id == "j1"
    assert receipt.document_id is None, (
        "document_id reports what the server actually sent, so it stays None "
        "when the server sent no such key -- it is not an alias"
    )
    assert receipt.status == "queued"


@pytest.mark.parametrize(
    "payload,expected",
    [
        ({"document_id": "d"}, "d"),
        ({"job_id": "j"}, "j"),
        ({"id": "i"}, "i"),
        ({"document_id": "d", "job_id": "j"}, "d"),  # server spelling wins
        ({"job_id": "j", "id": "i"}, "j"),
        ({}, None),
    ],
)
def test_the_identifier_precedence_is_a_DECISION_not_an_accident(payload, expected):
    """Three spellings, so the order has to be chosen rather than inherited.

    `document_id` wins because it is what the gateway sends today. `job_id`
    and `id` are kept so that a server which changes spelling does not
    reproduce this exact bug in the other direction.
    """
    assert DocumentIngestReceipt.from_payload(payload).job_id == expected


def test_raw_preserves_the_whole_body_either_way():
    """`raw` is why this was recoverable rather than lost.

    Worth pinning: it is the reason this was an invisibility bug and not a
    data-loss one, and anything that drops `raw` would upgrade the severity.
    """
    assert DocumentIngestReceipt.from_payload(SERVER_202).raw == SERVER_202
    assert DocumentIngestReceipt.from_payload(FIXTURE_202).raw == FIXTURE_202


def test_a_202_does_NOT_mean_a_document_exists():
    """Documentation as an assertion, because the docstring used to mislead.

    The handler validates, stores nothing (`# TODO: wire to platform ingest
    once finalized`) and mints the id from uuid4. The published contract is
    honest -- its summary is "Ingest a document (mock queue)" and its 202
    declares no properties -- but the SDK docstring said to "poll the surface
    that owns the result", which implied such a surface exists.

    This asserts the corrected wording is present, so the caveat cannot be
    tidied away without a test failing.
    """
    from eventium.resources import _async, _sync

    for module in (_sync, _async):
        doc = module.__dict__[
            "DocumentsResource" if module is _sync else "AsyncDocumentsResource"
        ].ingest.__doc__
        assert doc is not None
        assert "mock" in doc.lower(), (
            "the ingest docstring must say the operation is published as a "
            "mock; a caller storing the returned id needs to know it refers "
            "to nothing"
        )
