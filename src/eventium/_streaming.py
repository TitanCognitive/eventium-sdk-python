"""NDJSON event streams.

``POST /api/chat/stream`` answers ``application/x-ndjson``: one
``eventium.chat.event.v1`` object per line, in ``sequence`` order, ending with
a ``done`` event. It is not Server-Sent Events, so there is no ``data:``
prefix and no SSE framing -- a client written against SSE reads the whole
body as one unparseable blob.

Two properties of this transport decide the design here:

* The HTTP status is 200 before the first event exists, so a failure arrives
  *inside* the stream as an ``error`` event. A client that only checks the
  status reports a failed request as a success with no content.
* The gateway accepts ``Last-Event-ID`` on the request, so an interrupted
  stream can be resumed instead of re-running the whole turn.
  :attr:`ChatStream.last_event_id` is what you hand back to resume.
"""

from __future__ import annotations

import json
from typing import Any, AsyncIterator, Iterable, Iterator, List, Optional

from ._errors import APIResponseValidationError, StreamError
from ._models import ChatEvent

__all__ = ["ChatStream", "AsyncChatStream"]


class _StreamState:
    """Parsing and termination bookkeeping shared by both stream flavours."""

    def __init__(self, *, strict_sequence: bool = True) -> None:
        self.last_event_id: Optional[str] = None
        self.last_sequence: Optional[int] = None
        self.request_id: Optional[str] = None
        self.saw_terminal = False
        self.strict_sequence = strict_sequence
        self._buffer = ""

    def feed(self, chunk: str) -> List[ChatEvent]:
        """Accumulate ``chunk`` and return every complete event in it.

        Buffering is needed because a chunk boundary can land anywhere,
        including mid-object; splitting each chunk on newlines independently
        would corrupt exactly the large events that get split.

        Parsing deliberately does **not** interpret the events it produces.
        A transport may hand over the whole response in one chunk, so if
        termination and error detection happened here, a consumer that
        stopped at the second of five events would still be told the stream
        completed. :meth:`observe` is called per event as it is yielded.
        """

        self._buffer += chunk
        events: List[ChatEvent] = []
        while True:
            newline = self._buffer.find("\n")
            if newline < 0:
                break
            line = self._buffer[:newline]
            self._buffer = self._buffer[newline + 1 :]
            event = self._parse_line(line)
            if event is not None:
                events.append(event)
        return events

    def finish(self) -> List[ChatEvent]:
        """Flush a final line that arrived without a trailing newline."""

        remainder, self._buffer = self._buffer, ""
        event = self._parse_line(remainder)
        return [event] if event is not None else []

    def _parse_line(self, line: str) -> Optional[ChatEvent]:
        text = line.strip()
        if not text:
            return None
        try:
            payload = json.loads(text)
        except ValueError as exc:
            raise APIResponseValidationError(
                f"chat stream produced a line that is not JSON: {exc}",
                body=text[:500],
            ) from exc
        return ChatEvent.from_payload(payload)

    def observe(self, event: ChatEvent) -> None:
        """Record one event as consumed, and raise if it is a failure."""

        if event.event_id:
            self.last_event_id = event.event_id
        if event.request_id and not self.request_id:
            self.request_id = event.request_id
        if isinstance(event.sequence, int):
            if (
                self.strict_sequence
                and self.last_sequence is not None
                and event.sequence <= self.last_sequence
            ):
                raise StreamError(
                    f"chat stream events arrived out of order: sequence {event.sequence} "
                    f"followed {self.last_sequence}",
                    code="STREAM_OUT_OF_ORDER",
                    request_id=self.request_id or "",
                )
            self.last_sequence = event.sequence
        if event.is_terminal:
            self.saw_terminal = True
        if event.type == "error":
            data = event.data
            raise StreamError(
                str(data.get("message") or "chat stream reported an error"),
                code=str(data.get("code") or "STREAM_ERROR"),
                request_id=event.request_id or self.request_id or "",
                details=data,
                retryable=bool(data.get("retryable", False)),
            )

    def assert_complete(self) -> None:
        if not self.saw_terminal:
            raise StreamError(
                "chat stream ended without a terminal event; the turn may be "
                "incomplete. Resume with last_event_id="
                f"{self.last_event_id!r}",
                code="STREAM_TRUNCATED",
                request_id=self.request_id or "",
                retryable=True,
            )


class ChatStream:
    """A synchronous iterator over :class:`~eventium.ChatEvent` records.

    Use it as a context manager so the underlying HTTP response is released
    even when you stop reading early::

        with client.chat.stream(...) as stream:
            for event in stream:
                print(event.text, end="")
                if some_condition:
                    break   # cancels: the connection is closed on exit

    Breaking out of the loop closes the response, which is how a caller
    cancels a turn from the client side. :attr:`completed` then reports
    ``False``, so a partial read is never mistaken for a finished one.
    """

    def __init__(self, chunks: Iterable[str], *, close: Any = None, strict_sequence: bool = True):
        self._chunks = chunks
        self._close = close
        self._state = _StreamState(strict_sequence=strict_sequence)
        self._closed = False

    def __iter__(self) -> Iterator[ChatEvent]:
        try:
            for chunk in self._chunks:
                for event in self._state.feed(chunk):
                    self._state.observe(event)
                    yield event
            for event in self._state.finish():
                self._state.observe(event)
                yield event
            self._state.assert_complete()
        finally:
            self.close()

    def __enter__(self) -> "ChatStream":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._close is not None:
            self._close()

    @property
    def last_event_id(self) -> Optional[str]:
        """The newest ``event_id`` seen; pass it as ``last_event_id`` to resume."""

        return self._state.last_event_id

    @property
    def request_id(self) -> Optional[str]:
        return self._state.request_id

    @property
    def completed(self) -> bool:
        """Whether a terminal event was observed."""

        return self._state.saw_terminal

    def text(self) -> str:
        """Consume the stream and return the concatenated assistant text.

        Convenience for the common case where only the final answer matters.
        It still raises on an in-stream error or a truncated stream, so it is
        not a way to ignore failures.
        """

        return "".join(event.text for event in self)


class AsyncChatStream:
    """The asynchronous counterpart of :class:`ChatStream`."""

    def __init__(
        self,
        chunks: AsyncIterator[str],
        *,
        close: Any = None,
        strict_sequence: bool = True,
    ):
        self._chunks = chunks
        self._close = close
        self._state = _StreamState(strict_sequence=strict_sequence)
        self._closed = False

    async def __aiter__(self) -> AsyncIterator[ChatEvent]:
        try:
            async for chunk in self._chunks:
                for event in self._state.feed(chunk):
                    self._state.observe(event)
                    yield event
            for event in self._state.finish():
                self._state.observe(event)
                yield event
            self._state.assert_complete()
        finally:
            await self.aclose()

    async def __aenter__(self) -> "AsyncChatStream":
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._close is not None:
            await self._close()

    @property
    def last_event_id(self) -> Optional[str]:
        return self._state.last_event_id

    @property
    def request_id(self) -> Optional[str]:
        return self._state.request_id

    @property
    def completed(self) -> bool:
        return self._state.saw_terminal

    async def text(self) -> str:
        """Consume the stream and return the concatenated assistant text."""

        parts: List[str] = []
        async for event in self:
            parts.append(event.text)
        return "".join(parts)
