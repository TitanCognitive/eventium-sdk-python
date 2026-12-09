"""The SSE reader for ``POST /api/dev/agent/turn``.

Frames are asserted against the gateway's actual emitter,
``dev_agent/routes.py:_sse`` -- ``f"data: {json.dumps(payload)}\\n\\n"`` --
rather than against the content type, because the content type does not say
which SSE fields are used. This server uses ``data:`` only.
"""

from __future__ import annotations

import json

import pytest

from eventium._errors import APIResponseValidationError, StreamError
from eventium._sse import AgentStream, _SseState


def sse(payload: dict) -> str:
    """Exactly what the gateway emits, for one frame."""
    return "data: %s\n\n" % json.dumps(payload)


def turn(*payloads: dict) -> list[str]:
    return [sse(p) for p in payloads]


TURN_START = {"type": "turn_start", "sequence": 1, "durability": "replayable"}
DELTA = {"type": "text_delta", "sequence": 2, "durability": "replayable", "text": "hi"}
TURN_END = {"type": "turn_end", "sequence": 3, "durability": "replayable"}


# -- framing ----------------------------------------------------------


def test_the_gateways_exact_frame_format_parses():
    events = list(AgentStream(turn(TURN_START, DELTA, TURN_END)))
    assert [e.type for e in events] == ["turn_start", "text_delta", "turn_end"]
    assert [e.sequence for e in events] == [1, 2, 3]


def test_a_chunk_boundary_INSIDE_a_frame_does_not_corrupt_it():
    """The reason buffering exists, and the failure it prevents is silent.

    Splitting each chunk independently would corrupt exactly the large frames
    that get split, so this cuts mid-JSON on purpose.
    """
    body = "".join(turn(TURN_START, DELTA, TURN_END))
    cut = body.index('"text_delta"') + 4
    events = list(AgentStream([body[:cut], body[cut:]]))
    assert [e.type for e in events] == ["turn_start", "text_delta", "turn_end"]
    assert events[1].text == "hi"


def test_multi_line_data_joins_with_a_NEWLINE_not_empty_string():
    """Joining with "" would produce different, still-valid JSON.

    That is the dangerous version: `{"a":1,\\n"b":2}` concatenated without the
    newline is `{"a":1,"b":2}` and parses fine, so a wrong join is invisible
    on compact payloads and corrupts only the ones containing strings with
    meaningful newlines.
    """
    payload = {"type": "text_delta", "sequence": 1, "text": "line1\nline2"}
    raw = json.dumps(payload, indent=1)
    frame = "".join("data: %s\n" % line for line in raw.split("\n")) + "\n"
    (event,) = list(AgentStream([frame]))
    assert event.data == payload
    assert event.text == "line1\nline2"


def test_CRLF_framing_is_accepted():
    """A proxy may rewrite the separator, and the spec permits either."""
    body = "".join(turn(TURN_START, TURN_END)).replace("\n", "\r\n")
    assert [e.type for e in AgentStream([body])] == ["turn_start", "turn_end"]


def test_comments_and_keepalives_are_IGNORED_not_parsed_as_data():
    """`: ping` is a frame the server considers empty.

    Treating it as data would attempt to JSON-parse a keep-alive and fail the
    whole turn on a frame that carries nothing.
    """
    body = ": ping\n\n" + sse(TURN_START) + ":\n\n" + sse(TURN_END)
    assert [e.type for e in AgentStream([body])] == ["turn_start", "turn_end"]


def test_a_frame_with_no_data_field_yields_no_event():
    """`event:`/`id:` with no `data:` is legal and has no payload."""
    body = "event: ping\nid: 7\n\n" + sse(TURN_END)
    events = list(AgentStream([body]))
    assert [e.type for e in events] == ["turn_end"]


def test_a_final_frame_without_its_blank_line_is_still_delivered():
    """Truncation must not discard a terminal frame.

    Dropping it would convert a lost event into a stream that merely looks
    incomplete, which is a worse diagnosis than the truth.
    """
    body = sse(TURN_START) + "data: %s" % json.dumps(TURN_END)
    assert [e.type for e in AgentStream([body])] == ["turn_start", "turn_end"]


def test_non_JSON_data_raises_rather_than_yielding_a_blank_event():
    with pytest.raises(APIResponseValidationError):
        list(AgentStream(["data: not json at all\n\n"]))


# -- the durability contract -----------------------------------------


def test_an_ABSENT_durability_stays_None_and_is_NOT_inferred_from_the_type():
    """The server's own instruction, honoured.

    `dev_agent/routes.py`: "Omitted rather than guessed for an unknown type.
    The client reads an absent value as 'unclassified' and falls back to its
    previous behaviour, which is safer than asserting `replayable` for
    something this table has not considered."

    `text_delta` IS in the server's replayable table, so a client that
    inferred durability from the type would fill this in and look correct.
    That is exactly the bug: the server declined to classify THIS frame.
    """
    unclassified = {"type": "text_delta", "sequence": 1, "text": "x"}
    (event,) = list(AgentStream([sse(unclassified)], strict_sequence=False))
    assert event.durability is None, (
        "an omitted durability means UNCLASSIFIED; inferring it from the type "
        "would replay a frame the server refused to mark replayable"
    )


def test_a_PRESENT_durability_is_reported_verbatim():
    """The control that makes the previous test meaningful.

    Without it, a reader that always returned None would pass.
    """
    events = list(AgentStream(turn(TURN_START, {"type": "usage", "sequence": 2,
                                                "durability": "audit"}, TURN_END)))
    assert [e.durability for e in events] == ["replayable", "audit", "replayable"]


# -- ordering and failure --------------------------------------------


def test_out_of_order_sequences_raise():
    body = "".join(turn(TURN_START, {"type": "text_delta", "sequence": 1}))
    with pytest.raises(StreamError) as caught:
        list(AgentStream([body]))
    assert caught.value.code == "STREAM_OUT_OF_ORDER"


def test_strict_sequence_can_be_disabled():
    """The control for the arm above, so it is not asserting a constant."""
    body = "".join(turn(TURN_START, {"type": "text_delta", "sequence": 1}))
    assert len(list(AgentStream([body], strict_sequence=False))) == 2


def test_an_error_frame_raises_with_the_servers_own_code():
    """A 200 arrives before the first frame, so failure lives INSIDE the stream.

    A consumer that only checked the status would report this turn as a
    success with partial content.
    """
    body = sse(TURN_START) + sse(
        {"type": "error", "sequence": 2, "durability": "audit",
         "code": "PROVIDER_CREDITS_EXHAUSTED", "message": "no credits"}
    )
    with pytest.raises(StreamError) as caught:
        list(AgentStream([body]))
    assert caught.value.code == "PROVIDER_CREDITS_EXHAUSTED"
    assert "no credits" in str(caught.value)


def test_a_stream_that_ENDS_without_a_terminal_frame_is_incomplete():
    stream = AgentStream(turn(TURN_START, DELTA))
    assert [e.type for e in stream] == ["turn_start", "text_delta"]
    assert stream.completed is False
    with pytest.raises(StreamError) as caught:
        stream.assert_complete()
    assert caught.value.code == "STREAM_INCOMPLETE"


def test_a_complete_turn_satisfies_assert_complete():
    stream = AgentStream(turn(TURN_START, DELTA, TURN_END))
    list(stream)
    assert stream.completed is True
    stream.assert_complete()
    assert stream.text == "hi"


# -- the cross-framing hazard, in BOTH directions ---------------------


def test_an_NDJSON_body_fed_to_the_SSE_READER_does_not_silently_parse():
    """One gateway, two framings, and no type-level protection against mixing.

    `/api/chat/stream` is `application/x-ndjson`; this route is
    `text/event-stream`. An NDJSON body has no blank-line frame terminators,
    so it must NOT come back as a happy empty stream -- that is the failure
    mode that looks like "the model said nothing".
    """
    ndjson = "".join(
        json.dumps(p) + "\n" for p in (TURN_START, DELTA, TURN_END)
    )
    with pytest.raises(APIResponseValidationError):
        list(AgentStream([ndjson]))


def test_an_SSE_body_fed_to_the_NDJSON_reader_also_fails_loudly():
    """The other direction, asserted here because the hazard is symmetric.

    `_streaming`'s own docstring says a client written against SSE reads an
    NDJSON body as one unparseable blob. The converse is this: the NDJSON
    reader sees `data: {...}` lines, which are not JSON.
    """
    from eventium._streaming import ChatStream

    with pytest.raises(APIResponseValidationError):
        list(ChatStream([sse(TURN_START)]))


# -- what this transport cannot do -----------------------------------


def test_there_is_no_resume_token_because_the_server_sends_no_id():
    """A developer coming from the chat stream will expect resume. There is none.

    The chat transport accepts `Last-Event-ID` and `ChatStream.last_event_id`
    is the token to hand back. This route accepts no such header -- measured,
    it appears nowhere in `dev_agent/routes.py` -- and emits no SSE `id:`, so
    there is nothing to resume from.
    """
    stream = AgentStream(turn(TURN_START, TURN_END))
    list(stream)
    assert stream.last_event_id is None


def test_an_id_field_WOULD_be_read_if_the_server_began_sending_one():
    """Forward compatibility, asserted so it is not accidental.

    The envelope fields are parsed even though this server omits them, so a
    server that starts sending `id:` is read correctly rather than ignored.
    """
    body = "id: evt-9\ndata: %s\n\n" % json.dumps(TURN_END)
    (event,) = list(AgentStream([body]))
    assert event.event_id == "evt-9"


def test_tool_ids_in_a_payload_are_NOT_treated_as_event_ids():
    """A shared name is not a shared concept.

    `{"kind": "tool", "id": ...}` is a tool-call identifier. Reading it as an
    SSE event id would manufacture a resume token for a stream that cannot
    resume.
    """
    body = sse({"type": "tool_use_start", "sequence": 1, "id": "call_123"}) + sse(TURN_END)
    stream = AgentStream([body])
    list(stream)
    assert stream.last_event_id is None


# -- lifecycle --------------------------------------------------------


def test_the_transport_is_closed_even_when_the_consumer_stops_early():
    class Closer:
        closed = False

        def close(self) -> None:
            self.closed = True

    closer = Closer()
    stream = AgentStream(turn(TURN_START, DELTA, TURN_END), close=closer)
    for _ in stream:
        break
    stream.close()
    assert closer.closed is True


def test_feed_does_not_interpret_so_early_exit_is_not_reported_complete():
    """Parsing and interpretation are separate on purpose.

    A transport may hand over the whole body in one chunk. If termination were
    detected during parsing, a consumer that stopped at the first of three
    frames would still be told the turn completed.
    """
    state = _SseState()
    events = state.feed("".join(turn(TURN_START, DELTA, TURN_END)))
    assert len(events) == 3
    assert state.saw_terminal is False, "parsing must not mark termination"
    state.observe(events[0])
    assert state.saw_terminal is False
