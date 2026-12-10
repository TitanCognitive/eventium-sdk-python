"""Server-Sent Events streams.

``POST /api/dev/agent/turn`` answers **``text/event-stream``**, while
``POST /api/chat/stream`` answers ``application/x-ndjson``. **One gateway, two
streaming framings**, and :mod:`._streaming` already names the hazard in the
other direction: *"a client written against SSE reads the whole body as one
unparseable blob."* The converse is just as bad -- the NDJSON reader fed an SSE
body sees ``data: {...}`` lines, which are not JSON, and raises
:class:`APIResponseValidationError` on every frame. So the two cannot share a
parser, and pointing ``stream_ndjson`` at the agent turn is a mistake the type
system will not catch.

WHAT THE GATEWAY ACTUALLY SENDS, measured at ``dev_agent/routes.py`` rather
than assumed from the content type:

```
_sse(payload) -> f"data: {json.dumps(payload)}\\n\\n"
```

**``data:`` only.** No ``event:`` field, no ``id:`` field. The event's kind
lives in the payload as ``type``, and the payload also carries:

* ``sequence`` -- 1-based, monotonic, stamped per turn by ``_Sequencer``;
* ``durability`` -- ``"replayable"`` or ``"audit"``, and **omitted** for a type
  the server's table does not know.

Two consequences worth stating, because both are easy to assume wrongly:

**1. There is no resume on this stream.** :attr:`ChatStream.last_event_id`
exists because the chat transport accepts ``Last-Event-ID``. This one does
not -- measured, the header appears nowhere in the route -- and there is no SSE
``id:`` field to populate it from. A developer who has used the chat stream
will expect resume to transfer. It does not. (The ``id`` fields inside
``tool`` payloads are tool-call identifiers, a different concept that merely
shares the name.)

**2. An absent ``durability`` means UNCLASSIFIED, not a default.** The server
omits it deliberately, and says so: *"Omitted rather than guessed for an
unknown type. The client reads an absent value as 'unclassified' and falls back
to its previous behaviour, which is safer than asserting ``replayable`` for
something this table has not considered."* So :attr:`AgentEvent.durability`
stays ``None`` and is never filled in from the type. A client that defaulted it
to ``"replayable"`` would replay something the server declined to classify.

This module deliberately does **not** model the payload into typed fields
beyond the envelope. The contract declares ``text/event-stream`` with no
schema, and inventing field names for an unschema'd body is the same mistake
:meth:`MediaResource.init_upload` already refuses to make. ``AgentEvent.data``
is the parsed JSON; ``raw`` is the frame as it arrived.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Dict, Iterable, Iterator, List, Optional

from ._errors import APIResponseValidationError, StreamError

__all__ = ["AgentEvent", "AgentStream", "AsyncAgentStream"]

#: Frame types the gateway's durability table classifies. Kept for reference
#: and for the terminal check -- NOT used to infer a missing `durability`.
REPLAYABLE_TYPES = frozenset(
    {
        "turn_start",
        "text_delta",
        "tool_use_start",
        "tool_use_delta",
        "tool_use_end",
        "turn_end",
    }
)
AUDIT_TYPES = frozenset({"usage", "error"})

#: A turn is over after one of these. `error` is terminal as well as audit.
TERMINAL_TYPES = frozenset({"turn_end", "error"})


@dataclass
class AgentEvent:
    """One SSE frame from ``POST /api/dev/agent/turn``.

    ``type``, ``sequence`` and ``durability`` are read from the payload because
    that is where this gateway puts them. ``event`` and ``event_id`` come from
    the SSE envelope and are ``None`` against the current server, which sends
    neither -- they exist so that a server which starts sending them is read
    correctly rather than silently ignored.
    """

    data: Any = None
    raw: str = ""
    event: Optional[str] = None
    event_id: Optional[str] = None
    retry: Optional[int] = None

    @property
    def type(self) -> Optional[str]:
        """The frame's kind, from the payload's ``type``."""

        if isinstance(self.data, dict):
            value = self.data.get("type")
            return value if isinstance(value, str) else None
        return None

    @property
    def sequence(self) -> Optional[int]:
        if isinstance(self.data, dict) and isinstance(self.data.get("sequence"), int):
            return self.data["sequence"]
        return None

    @property
    def durability(self) -> Optional[str]:
        """``"replayable"``, ``"audit"``, or ``None`` for UNCLASSIFIED.

        ``None`` is a real answer, not a missing one, and must not be inferred
        from :attr:`type`. See this module's docstring.
        """

        if isinstance(self.data, dict):
            value = self.data.get("durability")
            return value if isinstance(value, str) else None
        return None

    @property
    def is_terminal(self) -> bool:
        return self.type in TERMINAL_TYPES

    @property
    def text(self) -> str:
        """The incremental text on a ``text_delta``, else ``""``."""

        if isinstance(self.data, dict):
            for key in ("text", "delta", "content"):
                value = self.data.get(key)
                if isinstance(value, str):
                    return value
        return ""


class _SseState:
    """SSE frame assembly, mirroring ``_StreamState``'s division of labour.

    Buffering matters for the same reason it does there: a chunk boundary can
    land anywhere, including inside a frame, so each chunk cannot be parsed
    independently. Here the unit is a **frame** terminated by a blank line,
    not a line, which is the whole difference from NDJSON.

    As in ``_StreamState``, parsing does not interpret. A transport may deliver
    the entire body in one chunk, so if termination were detected here a
    consumer that stopped early would still be told the turn completed.
    :meth:`observe` runs per event as it is yielded.
    """

    def __init__(self, *, strict_sequence: bool = True) -> None:
        self.last_sequence: Optional[int] = None
        self.last_event_id: Optional[str] = None
        self.saw_terminal = False
        self.strict_sequence = strict_sequence
        self._buffer = ""

    def feed(self, chunk: str) -> List[AgentEvent]:
        self._buffer += chunk
        events: List[AgentEvent] = []
        while True:
            # A frame ends at a blank line. Accept \n\n and \r\n\r\n, because
            # the spec allows either and a proxy may rewrite one into the other.
            cut = -1
            width = 0
            for sep in ("\r\n\r\n", "\n\n", "\r\r"):
                found = self._buffer.find(sep)
                if found >= 0 and (cut < 0 or found < cut):
                    cut, width = found, len(sep)
            if cut < 0:
                break
            frame = self._buffer[:cut]
            self._buffer = self._buffer[cut + width :]
            event = self._parse_frame(frame)
            if event is not None:
                events.append(event)
        return events

    def finish(self) -> List[AgentEvent]:
        """Flush a final frame that arrived without its blank-line terminator.

        A truncated connection is the common cause, so the frame is parsed
        rather than discarded: dropping it would turn a lost terminal event
        into a stream that merely looks incomplete.
        """

        remainder, self._buffer = self._buffer, ""
        event = self._parse_frame(remainder)
        return [event] if event is not None else []

    def _parse_frame(self, frame: str) -> Optional[AgentEvent]:
        if not frame.strip():
            return None

        data_lines: List[str] = []
        name: Optional[str] = None
        event_id: Optional[str] = None
        retry: Optional[int] = None
        recognised = 0
        unrecognised: List[str] = []

        for line in frame.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
            if not line or line.startswith(":"):
                # A comment, or the keep-alive a proxy may inject. Ignoring it
                # is required, not optional: treating `: ping` as data would
                # fail JSON parsing on a frame the server considers empty.
                continue
            field_name, _, value = line.partition(":")
            if value.startswith(" "):
                # Exactly one leading space is part of the framing, not data.
                value = value[1:]
            if field_name == "data":
                data_lines.append(value)
                recognised += 1
            elif field_name == "event":
                name = value
                recognised += 1
            elif field_name == "id":
                event_id = value
                recognised += 1
            elif field_name == "retry":
                try:
                    retry = int(value)
                except ValueError:
                    retry = None
                recognised += 1
            else:
                unrecognised.append(line)

        if not data_lines:
            if recognised == 0 and unrecognised:
                # 🔴 NOT an empty frame -- a body that is not SSE at all.
                #
                # The SSE spec says to ignore unknown fields, and obeying that
                # literally here is actively harmful: an `application/x-ndjson`
                # body has no blank-line terminators, so the whole thing
                # arrives as ONE "frame" of lines like `{"type":"turn_start"…}`
                # whose `partition(":")` field name is `{"type"`. Every line is
                # "unknown", nothing yields data, and the consumer gets a
                # SILENTLY EMPTY STREAM -- indistinguishable from a turn that
                # produced nothing.
                #
                # This gateway serves BOTH framings on different routes with
                # nothing at the type level to stop them being swapped, so the
                # cheap, loud failure is worth the deliberate spec deviation.
                # A frame with at least one real SSE field is still handled
                # per spec; only a frame with NO SSE fields at all raises.
                raise APIResponseValidationError(
                    "this is not a Server-Sent Events body: a frame of %d "
                    "line(s) contained no SSE field. If this came from "
                    "/api/chat/stream it is application/x-ndjson and needs the "
                    "NDJSON reader, not this one." % len(unrecognised),
                    body="\n".join(unrecognised)[:500],
                )
            # A frame carrying only `event:` or `id:` is legal and has no
            # payload. Returning None keeps it out of the consumer's iteration
            # rather than yielding an event whose `data` is meaningless.
            return None

        # Multi-line data joins with newline -- NOT with "" -- or a payload
        # split across lines silently becomes different JSON.
        body = "\n".join(data_lines)
        try:
            payload: Any = json.loads(body)
        except ValueError as exc:
            raise APIResponseValidationError(
                "the agent stream produced a data frame that is not JSON: %s" % exc,
                body=body[:500],
            ) from exc
        return AgentEvent(
            data=payload, raw=frame, event=name, event_id=event_id, retry=retry
        )

    def observe(self, event: AgentEvent) -> None:
        """Record one event as consumed, and raise if it is a failure."""

        if event.event_id:
            self.last_event_id = event.event_id
        sequence = event.sequence
        if sequence is not None:
            if (
                self.strict_sequence
                and self.last_sequence is not None
                and sequence <= self.last_sequence
            ):
                raise StreamError(
                    "agent stream frames arrived out of order: sequence %d "
                    "followed %d" % (sequence, self.last_sequence),
                    code="STREAM_OUT_OF_ORDER",
                    request_id="",
                )
            self.last_sequence = sequence
        if event.is_terminal:
            self.saw_terminal = True
        if event.type == "error":
            payload = event.data if isinstance(event.data, dict) else {}
            raise StreamError(
                str(payload.get("message") or payload.get("error") or "agent turn failed"),
                code=str(payload.get("code") or "AGENT_TURN_ERROR"),
                request_id=str(payload.get("request_id") or ""),
            )

    def assert_complete(self) -> None:
        """Raise unless a terminal frame was seen.

        A 200 arrives before the first frame exists, so a turn that dies
        mid-stream is indistinguishable from a short one unless the terminal
        frame is required. This is the same reasoning as the NDJSON stream's
        `done` check.
        """

        if not self.saw_terminal:
            raise StreamError(
                "the agent stream ended without a terminal frame "
                "(expected one of: %s)" % ", ".join(sorted(TERMINAL_TYPES)),
                code="STREAM_INCOMPLETE",
                request_id="",
            )


class AgentStream:
    """An iterable of :class:`AgentEvent`, closing its transport on exit.

    Mirrors :class:`ChatStream` so the two read the same way, with one
    deliberate difference: there is **no** ``last_event_id`` resume property
    pointing at a resumable transport, because this route does not accept
    ``Last-Event-ID``. :attr:`last_event_id` reports what the envelope carried
    (``None`` against the current server) and is not a resume token.
    """

    def __init__(
        self,
        chunks: Iterable[str],
        *,
        close: Any = None,
        strict_sequence: bool = True,
    ) -> None:
        self._chunks = chunks
        self._close = close
        self._state = _SseState(strict_sequence=strict_sequence)
        self._text: List[str] = []

    def __iter__(self) -> Iterator[AgentEvent]:
        try:
            for chunk in self._chunks:
                for event in self._state.feed(chunk):
                    self._state.observe(event)
                    self._text.append(event.text)
                    yield event
            for event in self._state.finish():
                self._state.observe(event)
                self._text.append(event.text)
                yield event
        finally:
            self.close()

    def __enter__(self) -> "AgentStream":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()

    def close(self) -> None:
        closer, self._close = self._close, None
        if closer is not None:
            closer.close() if hasattr(closer, "close") else closer()

    @property
    def last_event_id(self) -> Optional[str]:
        """The last SSE ``id:`` seen -- ``None`` here, and NOT a resume token."""

        return self._state.last_event_id

    @property
    def completed(self) -> bool:
        return self._state.saw_terminal

    @property
    def text(self) -> str:
        """Everything the turn emitted as text, concatenated."""

        return "".join(self._text)

    def assert_complete(self) -> None:
        self._state.assert_complete()


class AsyncAgentStream:
    """The async counterpart of :class:`AgentStream`."""

    def __init__(
        self,
        chunks: AsyncIterator[str],
        *,
        close: Any = None,
        strict_sequence: bool = True,
    ) -> None:
        self._chunks = chunks
        self._close = close
        self._state = _SseState(strict_sequence=strict_sequence)
        self._text: List[str] = []

    async def __aiter__(self) -> AsyncIterator[AgentEvent]:
        try:
            async for chunk in self._chunks:
                for event in self._state.feed(chunk):
                    self._state.observe(event)
                    self._text.append(event.text)
                    yield event
            for event in self._state.finish():
                self._state.observe(event)
                self._text.append(event.text)
                yield event
        finally:
            await self.aclose()

    async def __aenter__(self) -> "AsyncAgentStream":
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        closer, self._close = self._close, None
        if closer is None:
            return
        # The client passes a bare async callable (mirroring AsyncChatStream),
        # while a transport object would expose `aclose`. Accept both rather
        # than assuming the shape the current caller happens to use.
        aclose = getattr(closer, "aclose", None)
        if aclose is not None:
            await aclose()
        elif callable(closer):
            await closer()

    @property
    def last_event_id(self) -> Optional[str]:
        return self._state.last_event_id

    @property
    def completed(self) -> bool:
        return self._state.saw_terminal

    @property
    def text(self) -> str:
        return "".join(self._text)

    def assert_complete(self) -> None:
        self._state.assert_complete()
