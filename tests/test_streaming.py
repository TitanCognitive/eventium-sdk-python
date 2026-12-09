"""NDJSON chat streaming: parsing, termination, cancellation, resumption."""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List

import httpx
import pytest
from conftest import canonical_error

import eventium

REQUEST_ID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"


def event(
    sequence: int,
    type_: str,
    data: Dict[str, Any] | None = None,
    *,
    event_id: str | None = None,
) -> Dict[str, Any]:
    return {
        "schema_version": "eventium.chat.event.v1",
        "event_id": event_id or f"evt-{sequence}",
        "request_id": REQUEST_ID,
        "sequence": sequence,
        "type": type_,
        "data": data or {},
        "occurred_at": f"2026-11-11T12:00:0{min(sequence, 9)}Z",
    }


def ndjson(events: Iterable[Dict[str, Any]], *, trailing_newline: bool = True) -> str:
    body = "\n".join(json.dumps(e) for e in events)
    return body + "\n" if trailing_newline else body


def stream_gateway(body: str, *, status: int = 200, chunk_size: int | None = None):
    """A transport that streams ``body``, optionally split into chunks."""

    def handler(_request: httpx.Request) -> httpx.Response:
        if chunk_size is None:
            return httpx.Response(
                status, content=body.encode(), headers={"Content-Type": "application/x-ndjson"}
            )
        pieces = [
            body[i : i + chunk_size].encode() for i in range(0, len(body), chunk_size)
        ]
        return httpx.Response(
            status,
            content=iter(pieces),
            headers={"Content-Type": "application/x-ndjson"},
        )

    return httpx.MockTransport(handler)


def make_client(transport: httpx.MockTransport) -> eventium.Eventium:
    return eventium.Eventium(
        api_key="evk_x",
        base_url="https://api.eventium.test",
        transport=transport,
        max_retries=0,
    )


HAPPY = [
    event(1, "request.accepted"),
    event(2, "atlas.evidence", {"source": "doc-1", "score": 0.91}),
    event(3, "response.delta", {"delta": "Red "}),
    event(4, "response.delta", {"delta": "is a colour."}),
    event(5, "done", {"message_id": "m-1"}),
]


def test_events_are_parsed_in_order():
    with make_client(stream_gateway(ndjson(HAPPY))) as client:
        with client.chat.stream(message="hi") as stream:
            events = list(stream)
    assert [e.type for e in events] == [
        "request.accepted",
        "atlas.evidence",
        "response.delta",
        "response.delta",
        "done",
    ]
    assert [e.sequence for e in events] == [1, 2, 3, 4, 5]


def test_delta_text_is_concatenated():
    with make_client(stream_gateway(ndjson(HAPPY))) as client:
        with client.chat.stream(message="hi") as stream:
            assert stream.text() == "Red is a colour."


def test_non_delta_events_contribute_no_text():
    with make_client(stream_gateway(ndjson(HAPPY))) as client:
        with client.chat.stream(message="hi") as stream:
            evidence = [e for e in stream if e.type == "atlas.evidence"]
    assert evidence[0].text == ""
    assert evidence[0].data["source"] == "doc-1"


def test_terminal_event_marks_the_stream_complete():
    with make_client(stream_gateway(ndjson(HAPPY))) as client:
        with client.chat.stream(message="hi") as stream:
            list(stream)
            assert stream.completed is True


def test_chunk_boundaries_mid_object_are_handled():
    # A chunk boundary can land anywhere, including inside a JSON object.
    body = ndjson(HAPPY)
    with make_client(stream_gateway(body, chunk_size=7)) as client:
        with client.chat.stream(message="hi") as stream:
            assert stream.text() == "Red is a colour."


def test_a_final_line_without_a_trailing_newline_is_still_parsed():
    with make_client(stream_gateway(ndjson(HAPPY, trailing_newline=False))) as client:
        with client.chat.stream(message="hi") as stream:
            events = list(stream)
    assert events[-1].type == "done"


def test_blank_lines_are_ignored():
    body = "\n\n" + ndjson(HAPPY) + "\n\n"
    with make_client(stream_gateway(body)) as client:
        with client.chat.stream(message="hi") as stream:
            assert len(list(stream)) == 5


# -- failure inside a 200 ---------------------------------------------


def test_an_error_event_raises_stream_error():
    body = ndjson(
        [
            event(1, "request.accepted"),
            event(
                2,
                "error",
                {
                    "code": "ATLAS_UNAVAILABLE",
                    "message": "memory authority unreachable",
                    "retryable": True,
                },
            ),
        ]
    )
    with make_client(stream_gateway(body)) as client:
        with pytest.raises(eventium.StreamError) as caught:
            with client.chat.stream(message="hi") as stream:
                list(stream)
    exc = caught.value
    assert exc.code == "ATLAS_UNAVAILABLE"
    assert exc.retryable is True
    assert exc.request_id == REQUEST_ID
    assert exc.details["message"] == "memory authority unreachable"


def test_a_truncated_stream_raises_rather_than_looking_successful():
    # The HTTP status was 200. Without a terminal event the turn is
    # incomplete, and silence here is how a caller ships a half answer.
    body = ndjson([event(1, "request.accepted"), event(2, "response.delta", {"delta": "Red"})])
    with make_client(stream_gateway(body)) as client:
        with pytest.raises(eventium.StreamError) as caught:
            with client.chat.stream(message="hi") as stream:
                list(stream)
    assert caught.value.code == "STREAM_TRUNCATED"
    assert caught.value.retryable is True


def test_out_of_order_sequences_are_detected():
    body = ndjson([event(1, "request.accepted"), event(1, "response.delta", {"delta": "x"})])
    with make_client(stream_gateway(body)) as client:
        with pytest.raises(eventium.StreamError) as caught:
            with client.chat.stream(message="hi") as stream:
                list(stream)
    assert caught.value.code == "STREAM_OUT_OF_ORDER"


def test_sequence_checking_can_be_relaxed():
    body = ndjson([event(2, "request.accepted"), event(1, "done")])
    with make_client(stream_gateway(body)) as client:
        stream = client.stream_ndjson(
            "/api/chat/stream", json_body={"message": "hi"}, strict_sequence=False
        )
        with stream:
            assert len(list(stream)) == 2


def test_a_non_json_line_is_a_validation_error():
    body = json.dumps(event(1, "request.accepted")) + "\nthis is not json\n"
    with make_client(stream_gateway(body)) as client:
        with pytest.raises(eventium.APIResponseValidationError):
            with client.chat.stream(message="hi") as stream:
                list(stream)


def test_an_http_error_is_raised_before_any_event_is_yielded():
    transport = httpx.MockTransport(
        lambda _r: httpx.Response(
            403, json=canonical_error("ENTITLEMENT_REQUIRED", "no chat access")
        )
    )
    with make_client(transport) as client:
        with pytest.raises(eventium.PermissionDeniedError) as caught:
            client.chat.stream(message="hi")
    assert caught.value.code == "ENTITLEMENT_REQUIRED"


# -- cancellation and resumption ---------------------------------------


def test_breaking_out_of_the_loop_cancels_and_reports_incomplete():
    with make_client(stream_gateway(ndjson(HAPPY))) as client:
        with client.chat.stream(message="hi") as stream:
            for e in stream:
                if e.type == "response.delta":
                    break
        assert stream.completed is False
        assert stream.last_event_id == "evt-3"


def test_last_event_id_tracks_the_newest_event():
    with make_client(stream_gateway(ndjson(HAPPY))) as client:
        with client.chat.stream(message="hi") as stream:
            list(stream)
        assert stream.last_event_id == "evt-5"
        assert stream.request_id == REQUEST_ID


def test_resumption_sends_the_last_event_id_header():
    captured: List[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            content=ndjson(HAPPY).encode(),
            headers={"Content-Type": "application/x-ndjson"},
        )

    with make_client(httpx.MockTransport(handler)) as client:
        with client.chat.stream(message="hi", last_event_id="evt-3") as stream:
            list(stream)
    assert captured[0].headers["last-event-id"] == "evt-3"


def test_the_stream_request_accepts_the_ndjson_content_type():
    captured: List[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200, content=ndjson(HAPPY).encode(), headers={"Content-Type": "application/x-ndjson"}
        )

    with make_client(httpx.MockTransport(handler)) as client:
        with client.chat.stream(message="hi") as stream:
            list(stream)
    assert captured[0].headers["accept"] == "application/x-ndjson"
    assert json.loads(captured[0].content)["message"] == "hi"


def test_thread_and_scope_arguments_are_serialised():
    captured: List[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200, content=ndjson(HAPPY).encode(), headers={"Content-Type": "application/x-ndjson"}
        )

    with make_client(httpx.MockTransport(handler)) as client:
        with client.chat.stream(
            message="hi",
            thread_id="t-1",
            workspace_id="0b1d1b2a-0000-4000-8000-000000000001",
        ) as stream:
            list(stream)
    body = json.loads(captured[0].content)
    assert body["thread_id"] == "t-1"
    assert body["workspace_id"] == "0b1d1b2a-0000-4000-8000-000000000001"


def test_an_empty_message_is_refused_before_a_request_is_sent():
    sent = {"n": 0}

    def handler(_request: httpx.Request) -> httpx.Response:
        sent["n"] += 1
        return httpx.Response(200, content=b"")

    with make_client(httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError, match="message"):
            client.chat.stream(message="   ")
    assert sent["n"] == 0


def test_a_non_uuid_workspace_id_is_refused_locally():
    with make_client(stream_gateway(ndjson(HAPPY))) as client:
        with pytest.raises(ValueError, match="workspace_id"):
            client.chat.stream(message="hi", workspace_id="not-a-uuid")


# -- async -------------------------------------------------------------


async def test_async_stream_parses_and_completes():
    transport = stream_gateway(ndjson(HAPPY))
    async with eventium.AsyncEventium(
        api_key="evk_x",
        base_url="https://api.eventium.test",
        transport=transport,
        max_retries=0,
    ) as client:
        stream = await client.chat.stream(message="hi")
        async with stream:
            collected = [e async for e in stream]
        assert [e.type for e in collected][-1] == "done"
        assert stream.completed is True


async def test_async_stream_text():
    transport = stream_gateway(ndjson(HAPPY))
    async with eventium.AsyncEventium(
        api_key="evk_x",
        base_url="https://api.eventium.test",
        transport=transport,
        max_retries=0,
    ) as client:
        stream = await client.chat.stream(message="hi")
        async with stream:
            assert await stream.text() == "Red is a colour."


async def test_async_stream_raises_on_an_error_event():
    body = ndjson([event(1, "error", {"code": "BOOM", "message": "nope"})])
    async with eventium.AsyncEventium(
        api_key="evk_x",
        base_url="https://api.eventium.test",
        transport=stream_gateway(body),
        max_retries=0,
    ) as client:
        stream = await client.chat.stream(message="hi")
        with pytest.raises(eventium.StreamError) as caught:
            async with stream:
                [e async for e in stream]
    assert caught.value.code == "BOOM"


async def test_async_http_error_raises_before_the_stream_opens():
    transport = httpx.MockTransport(
        lambda _r: httpx.Response(401, json={"error": "Invalid API key"})
    )
    async with eventium.AsyncEventium(
        api_key="evk_x",
        base_url="https://api.eventium.test",
        transport=transport,
        max_retries=0,
    ) as client:
        with pytest.raises(eventium.AuthenticationError):
            await client.chat.stream(message="hi")
