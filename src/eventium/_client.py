"""The synchronous and asynchronous Eventium clients.

Both are thin wrappers over one request loop. The loop owns four concerns
that are easy to get subtly wrong and should exist exactly once:

1. **Credential placement.** The key goes in a header, never a query string,
   and is attached by :func:`~eventium._base.build_headers` rather than by
   each resource method.
2. **Error translation.** Every non-2xx becomes a typed exception carrying the
   machine-readable ``code`` and the server's own ``retryable`` statement.
3. **Retries.** Bounded, jittered, and refused for non-idempotent methods
   unless the server or the caller said a replay is safe.
4. **Redirects.** Not followed by default, and never followed across origins
   while carrying a credential.
"""

from __future__ import annotations

import asyncio
import json as jsonlib
from typing import Any, Dict, Mapping, Optional, Tuple, Type, TypeVar

import httpx

from . import _base
from ._base import ClientOptions, RetryPolicy, Timeout, resolve_options
from ._errors import (
    APIConnectionError,
    APIResponseValidationError,
    APITimeoutError,
    EventiumConfigError,
)
from ._streaming import AsyncChatStream, ChatStream

__all__ = ["Eventium", "AsyncEventium"]

_T = TypeVar("_T")

#: Statuses that carry a ``Location`` we may consider following.
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})

#: A hard ceiling on redirect hops, independent of ``follow_redirects``.
_MAX_REDIRECTS = 5


def _httpx_timeout(timeout: Timeout) -> httpx.Timeout:
    return httpx.Timeout(
        connect=timeout.connect,
        read=timeout.read,
        write=timeout.write,
        pool=timeout.pool,
    )


def _decode(response: httpx.Response) -> Tuple[Any, Optional[str]]:
    """Return ``(payload, raw_text)`` for a response body.

    ``payload`` is ``None`` when the body is empty or not JSON. The raw text
    is kept so an error can quote what actually arrived instead of reporting
    "could not parse" with nothing to show.
    """

    raw = response.text
    if not raw:
        return None, raw
    content_type = (response.headers.get("Content-Type") or "").split(";")[0].strip()
    if content_type and content_type not in {
        "application/json",
        "application/problem+json",
        "text/json",
    }:
        return None, raw
    try:
        return jsonlib.loads(raw), raw
    except ValueError:
        return None, raw


class _ClientBase:
    """Shared construction and request-planning logic."""

    def __init__(
        self,
        *,
        api_key: Optional[str] = None,
        bearer_token: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout: Any = None,
        max_retries: Optional[int] = None,
        retry: Optional[RetryPolicy] = None,
        default_headers: Optional[Mapping[str, str]] = None,
        follow_redirects: bool = False,
    ) -> None:
        self._options: ClientOptions = resolve_options(
            api_key=api_key,
            bearer_token=bearer_token,
            base_url=base_url,
            timeout=timeout,
            max_retries=max_retries,
            retry=retry,
            default_headers=default_headers,
            follow_redirects=follow_redirects,
        )

    # -- introspection -------------------------------------------------

    @property
    def base_url(self) -> str:
        return self._options.base_url

    @property
    def options(self) -> ClientOptions:
        """The resolved configuration. Its ``repr`` masks credentials."""

        return self._options

    @property
    def is_authenticated(self) -> bool:
        """Whether a credential was configured.

        This says a credential is *present*, not that it is valid; only a
        request can establish that. :meth:`Eventium.verify_credential` does
        exactly that against the cheapest authenticated operation.
        """

        return bool(self._options.api_key or self._options.bearer_token)

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(base_url={self.base_url!r}, "
            f"authenticated={self.is_authenticated!r})"
        )

    # -- request planning ----------------------------------------------

    def _plan(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Mapping[str, Any]],
        json_body: Optional[Mapping[str, Any]],
        headers: Optional[Mapping[str, str]],
        idempotency_key: Optional[str],
        request_id: Optional[str],
        accept: str,
    ) -> Tuple[str, str, Dict[str, Any], Dict[str, str]]:
        url = _base.join_url(self._options.base_url, path)
        request_headers = _base.build_headers(
            self._options,
            extra=headers,
            idempotency_key=idempotency_key,
            request_id=request_id,
            accept=accept,
        )
        if json_body is not None:
            request_headers.setdefault("Content-Type", "application/json")
        _base.log_request(method, url, request_headers, json_body)
        return method.upper(), url, _base.prune(params), request_headers

    def _redirect_target(
        self, response: httpx.Response, url: str
    ) -> Optional[str]:
        """Resolve a redirect we are willing to follow, or ``None``.

        Returning ``None`` makes the redirect itself the response, which then
        surfaces as a typed error rather than as a silent hop to somewhere the
        caller never asked for.
        """

        if response.status_code not in _REDIRECT_STATUSES:
            return None
        if not self._options.follow_redirects:
            return None
        location = response.headers.get("Location")
        if not location:
            return None
        allowed, reason = _base.redirect_is_safe(url, location)
        if not allowed:
            _base.logger.warning(
                "eventium refused a redirect while holding a credential: %s", reason
            )
            return None
        return str(httpx.URL(url).join(location))

    @staticmethod
    def _as_model(model: Type[_T], payload: Any, path: str) -> _T:
        try:
            return model.from_payload(payload)  # type: ignore[attr-defined]
        except TypeError as exc:
            raise APIResponseValidationError(
                f"{path} returned a body this SDK cannot read as {model.__name__}: {exc}",
                body=None if payload is None else jsonlib.dumps(payload)[:500],
            ) from exc


class Eventium(_ClientBase):
    """A synchronous Eventium API client.

    ::

        import os
        from eventium import Eventium

        client = Eventium(api_key=os.environ["EVENTIUM_API_KEY"])
        print(client.health.check().healthy)

    The credential is read from ``EVENTIUM_API_KEY`` when ``api_key`` is
    omitted, so production code need not mention it at all.

    Close it when you are finished, or use it as a context manager, so the
    connection pool is released::

        with Eventium() as client:
            ...

    ``transport=`` accepts an ``httpx`` transport, for a proxy, a custom
    connection pool, or a mock in tests. It replaces how bytes are moved and
    nothing else: the credential rules, retry policy and redirect handling in
    this class still apply, which is why there is no ``http_client=`` option
    that would hand those over too.
    """

    def __init__(self, *, transport: Optional[httpx.BaseTransport] = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._http = httpx.Client(
            timeout=_httpx_timeout(self._options.timeout),
            # Redirects are handled in this class so a cross-origin hop cannot
            # carry the credential; httpx must not follow them on its own.
            follow_redirects=False,
            transport=transport,
        )
        from .resources import build_sync_namespaces

        build_sync_namespaces(self)

    # -- lifecycle -----------------------------------------------------

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "Eventium":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()

    # -- transport -----------------------------------------------------

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Mapping[str, Any]] = None,
        json_body: Optional[Mapping[str, Any]] = None,
        headers: Optional[Mapping[str, str]] = None,
        idempotency_key: Optional[str] = None,
        request_id: Optional[str] = None,
        expect_json: bool = True,
    ) -> Any:
        """Send one request and return the decoded JSON body.

        Raises a subclass of :class:`~eventium.APIStatusError` for any non-2xx
        response, and :class:`~eventium.APIConnectionError` when no response
        was produced at all.
        """

        method, url, query, request_headers = self._plan(
            method,
            path,
            params=params,
            json_body=json_body,
            headers=headers,
            idempotency_key=idempotency_key,
            request_id=request_id,
            accept="application/json",
        )
        policy = self._options.retry
        attempt = 0
        hops = 0
        while True:
            try:
                response = self._http.request(
                    method, url, params=query or None, json=json_body, headers=request_headers
                )
            except httpx.TimeoutException as exc:
                if attempt < policy.max_retries and _base.should_retry_connection(
                    method=method, idempotency_key=idempotency_key
                ):
                    wait = policy.sleep_seconds(attempt)
                    _base.log_retry(method, url, attempt + 1, wait, "timeout")
                    _base.sleep_sync(wait)
                    attempt += 1
                    continue
                raise APITimeoutError(
                    f"{method} {path} timed out: {exc}", request_info=path
                ) from exc
            except httpx.HTTPError as exc:
                if attempt < policy.max_retries and _base.should_retry_connection(
                    method=method, idempotency_key=idempotency_key
                ):
                    wait = policy.sleep_seconds(attempt)
                    _base.log_retry(method, url, attempt + 1, wait, "connection error")
                    _base.sleep_sync(wait)
                    attempt += 1
                    continue
                raise APIConnectionError(
                    f"{method} {path} failed before a response arrived: {exc}",
                    request_info=path,
                ) from exc

            target = self._redirect_target(response, url)
            if target and hops < _MAX_REDIRECTS:
                hops += 1
                url = target
                continue

            payload, raw = _decode(response)
            _base.log_response(
                method, url, response.status_code, response.headers.get("X-Request-Id", "")
            )
            if response.status_code >= 300:
                from ._errors import error_from_response

                exc_obj = error_from_response(
                    response.status_code, dict(response.headers), payload, raw
                )
                if attempt < policy.max_retries and _base.should_retry_status(
                    exc_obj, method=method, idempotency_key=idempotency_key
                ):
                    wait = policy.sleep_seconds(attempt, exc_obj.retry_after)
                    _base.log_retry(method, url, attempt + 1, wait, exc_obj.code)
                    _base.sleep_sync(wait)
                    attempt += 1
                    continue
                raise exc_obj
            if not expect_json:
                return raw
            if payload is None and raw:
                raise APIResponseValidationError(
                    f"{method} {path} returned {response.status_code} with a non-JSON body",
                    body=raw[:500],
                )
            return payload

    def request_model(self, model: Type[_T], method: str, path: str, **kwargs: Any) -> _T:
        """:meth:`request`, then build ``model`` from the response body."""

        payload = self.request(method, path, **kwargs)
        return self._as_model(model, payload, path)

    def stream_ndjson(
        self,
        path: str,
        *,
        json_body: Optional[Mapping[str, Any]] = None,
        headers: Optional[Mapping[str, str]] = None,
        last_event_id: Optional[str] = None,
        request_id: Optional[str] = None,
        strict_sequence: bool = True,
    ) -> ChatStream:
        """Open an ``application/x-ndjson`` stream.

        The HTTP status is checked before the first event is yielded, so an
        authentication or entitlement failure raises immediately rather than
        appearing as an empty stream.
        """

        extra = dict(headers or {})
        if last_event_id:
            extra["Last-Event-ID"] = str(last_event_id)
        method, url, _query, request_headers = self._plan(
            "POST",
            path,
            params=None,
            json_body=json_body,
            headers=extra,
            idempotency_key=None,
            request_id=request_id,
            accept="application/x-ndjson",
        )
        context = self._http.stream(method, url, json=json_body, headers=request_headers)
        try:
            response = context.__enter__()
        except httpx.TimeoutException as exc:
            raise APITimeoutError(
                f"POST {path} timed out before the stream opened: {exc}",
                request_info=path,
            ) from exc
        except httpx.HTTPError as exc:
            raise APIConnectionError(
                f"POST {path} failed before the stream opened: {exc}",
                request_info=path,
            ) from exc

        if response.status_code >= 300:
            response.read()
            payload, raw = _decode(response)
            context.__exit__(None, None, None)
            from ._errors import error_from_response

            raise error_from_response(
                response.status_code, dict(response.headers), payload, raw
            )

        return ChatStream(
            response.iter_text(),
            close=lambda: context.__exit__(None, None, None),
            strict_sequence=strict_sequence,
        )

    def stream_sse(
        self,
        path: str,
        *,
        json_body: Optional[Mapping[str, Any]] = None,
        headers: Optional[Mapping[str, str]] = None,
        idempotency_key: Optional[str] = None,
        request_id: Optional[str] = None,
        strict_sequence: bool = True,
    ) -> "AgentStream":
        """Open a ``text/event-stream``.

        Separate from :meth:`stream_ndjson` because the gateway serves BOTH
        framings -- ``/api/dev/agent/turn`` is SSE, ``/api/chat/stream`` is
        NDJSON -- and the two cannot share a parser. See :mod:`._sse`.

        There is deliberately **no** ``last_event_id`` parameter: this route
        does not accept ``Last-Event-ID``, and offering the argument would
        imply a resume the transport cannot perform.

        As with the NDJSON stream, the HTTP status is checked before the first
        frame is yielded, so a 401/403/429 raises immediately instead of
        arriving as an empty stream.
        """

        from ._sse import AgentStream

        method, url, _query, request_headers = self._plan(
            "POST",
            path,
            params=None,
            json_body=json_body,
            headers=dict(headers or {}),
            idempotency_key=idempotency_key,
            request_id=request_id,
            accept="text/event-stream",
        )
        context = self._http.stream(method, url, json=json_body, headers=request_headers)
        try:
            response = context.__enter__()
        except httpx.TimeoutException as exc:
            raise APITimeoutError(
                f"POST {path} timed out before the stream opened: {exc}",
                request_info=path,
            ) from exc
        except httpx.HTTPError as exc:
            raise APIConnectionError(
                f"POST {path} failed before the stream opened: {exc}",
                request_info=path,
            ) from exc

        if response.status_code >= 300:
            response.read()
            payload, raw = _decode(response)
            context.__exit__(None, None, None)
            from ._errors import error_from_response

            raise error_from_response(
                response.status_code, dict(response.headers), payload, raw
            )

        return AgentStream(
            response.iter_text(),
            close=lambda: context.__exit__(None, None, None),
            strict_sequence=strict_sequence,
        )

    # -- convenience ---------------------------------------------------

    def verify_credential(self) -> bool:
        """Confirm the configured credential is accepted, cheaply.

        Calls ``GET /api/me/scopes`` and reports ``True`` on success, ``False``
        on a 401. Every other failure is raised, because "the gateway is down"
        and "your key is wrong" are different answers and collapsing them into
        ``False`` is how a client ends up telling a user to rotate a key that
        was fine.
        """

        from ._errors import AuthenticationError

        if not self.is_authenticated:
            raise EventiumConfigError(
                f"No credential configured: pass api_key= or set {_base.ENV_API_KEY}"
            )
        try:
            self.request("GET", "/api/me/scopes")
        except AuthenticationError:
            return False
        return True


class AsyncEventium(_ClientBase):
    """An asynchronous Eventium API client.

    ::

        import asyncio, os
        from eventium import AsyncEventium

        async def main():
            async with AsyncEventium(api_key=os.environ["EVENTIUM_API_KEY"]) as client:
                print((await client.health.check()).healthy)

        asyncio.run(main())

    The method names, arguments, models and exceptions are identical to
    :class:`Eventium`; only the ``await`` differs. That is enforced by a test
    comparing the two namespaces, so one cannot gain an operation the other
    lacks.
    """

    def __init__(
        self, *, transport: Optional[httpx.AsyncBaseTransport] = None, **kwargs: Any
    ) -> None:
        super().__init__(**kwargs)
        self._http = httpx.AsyncClient(
            timeout=_httpx_timeout(self._options.timeout),
            follow_redirects=False,
            transport=transport,
        )
        from .resources import build_async_namespaces

        build_async_namespaces(self)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> "AsyncEventium":
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        await self.aclose()

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Mapping[str, Any]] = None,
        json_body: Optional[Mapping[str, Any]] = None,
        headers: Optional[Mapping[str, str]] = None,
        idempotency_key: Optional[str] = None,
        request_id: Optional[str] = None,
        expect_json: bool = True,
    ) -> Any:
        """Send one request and return the decoded JSON body."""

        method, url, query, request_headers = self._plan(
            method,
            path,
            params=params,
            json_body=json_body,
            headers=headers,
            idempotency_key=idempotency_key,
            request_id=request_id,
            accept="application/json",
        )
        policy = self._options.retry
        attempt = 0
        hops = 0
        while True:
            try:
                response = await self._http.request(
                    method, url, params=query or None, json=json_body, headers=request_headers
                )
            except httpx.TimeoutException as exc:
                if attempt < policy.max_retries and _base.should_retry_connection(
                    method=method, idempotency_key=idempotency_key
                ):
                    wait = policy.sleep_seconds(attempt)
                    _base.log_retry(method, url, attempt + 1, wait, "timeout")
                    await asyncio.sleep(wait)
                    attempt += 1
                    continue
                raise APITimeoutError(
                    f"{method} {path} timed out: {exc}", request_info=path
                ) from exc
            except httpx.HTTPError as exc:
                if attempt < policy.max_retries and _base.should_retry_connection(
                    method=method, idempotency_key=idempotency_key
                ):
                    wait = policy.sleep_seconds(attempt)
                    _base.log_retry(method, url, attempt + 1, wait, "connection error")
                    await asyncio.sleep(wait)
                    attempt += 1
                    continue
                raise APIConnectionError(
                    f"{method} {path} failed before a response arrived: {exc}",
                    request_info=path,
                ) from exc

            target = self._redirect_target(response, url)
            if target and hops < _MAX_REDIRECTS:
                hops += 1
                url = target
                continue

            payload, raw = _decode(response)
            _base.log_response(
                method, url, response.status_code, response.headers.get("X-Request-Id", "")
            )
            if response.status_code >= 300:
                from ._errors import error_from_response

                exc_obj = error_from_response(
                    response.status_code, dict(response.headers), payload, raw
                )
                if attempt < policy.max_retries and _base.should_retry_status(
                    exc_obj, method=method, idempotency_key=idempotency_key
                ):
                    wait = policy.sleep_seconds(attempt, exc_obj.retry_after)
                    _base.log_retry(method, url, attempt + 1, wait, exc_obj.code)
                    await asyncio.sleep(wait)
                    attempt += 1
                    continue
                raise exc_obj
            if not expect_json:
                return raw
            if payload is None and raw:
                raise APIResponseValidationError(
                    f"{method} {path} returned {response.status_code} with a non-JSON body",
                    body=raw[:500],
                )
            return payload

    async def request_model(
        self, model: Type[_T], method: str, path: str, **kwargs: Any
    ) -> _T:
        payload = await self.request(method, path, **kwargs)
        return self._as_model(model, payload, path)

    async def stream_ndjson(
        self,
        path: str,
        *,
        json_body: Optional[Mapping[str, Any]] = None,
        headers: Optional[Mapping[str, str]] = None,
        last_event_id: Optional[str] = None,
        request_id: Optional[str] = None,
        strict_sequence: bool = True,
    ) -> AsyncChatStream:
        """Open an ``application/x-ndjson`` stream."""

        extra = dict(headers or {})
        if last_event_id:
            extra["Last-Event-ID"] = str(last_event_id)
        method, url, _query, request_headers = self._plan(
            "POST",
            path,
            params=None,
            json_body=json_body,
            headers=extra,
            idempotency_key=None,
            request_id=request_id,
            accept="application/x-ndjson",
        )
        context = self._http.stream(method, url, json=json_body, headers=request_headers)
        try:
            response = await context.__aenter__()
        except httpx.TimeoutException as exc:
            raise APITimeoutError(
                f"POST {path} timed out before the stream opened: {exc}",
                request_info=path,
            ) from exc
        except httpx.HTTPError as exc:
            raise APIConnectionError(
                f"POST {path} failed before the stream opened: {exc}",
                request_info=path,
            ) from exc

        if response.status_code >= 300:
            await response.aread()
            payload, raw = _decode(response)
            await context.__aexit__(None, None, None)
            from ._errors import error_from_response

            raise error_from_response(
                response.status_code, dict(response.headers), payload, raw
            )

        async def _close() -> None:
            await context.__aexit__(None, None, None)

        return AsyncChatStream(
            response.aiter_text(), close=_close, strict_sequence=strict_sequence
        )

    async def stream_sse(
        self,
        path: str,
        *,
        json_body: Optional[Mapping[str, Any]] = None,
        headers: Optional[Mapping[str, str]] = None,
        idempotency_key: Optional[str] = None,
        request_id: Optional[str] = None,
        strict_sequence: bool = True,
    ) -> "AsyncAgentStream":
        """Open a ``text/event-stream``. See the sync counterpart."""

        from ._sse import AsyncAgentStream

        method, url, _query, request_headers = self._plan(
            "POST",
            path,
            params=None,
            json_body=json_body,
            headers=dict(headers or {}),
            idempotency_key=idempotency_key,
            request_id=request_id,
            accept="text/event-stream",
        )
        context = self._http.stream(method, url, json=json_body, headers=request_headers)
        try:
            response = await context.__aenter__()
        except httpx.TimeoutException as exc:
            raise APITimeoutError(
                f"POST {path} timed out before the stream opened: {exc}",
                request_info=path,
            ) from exc
        except httpx.HTTPError as exc:
            raise APIConnectionError(
                f"POST {path} failed before the stream opened: {exc}",
                request_info=path,
            ) from exc

        if response.status_code >= 300:
            await response.aread()
            payload, raw = _decode(response)
            await context.__aexit__(None, None, None)
            from ._errors import error_from_response

            raise error_from_response(
                response.status_code, dict(response.headers), payload, raw
            )

        async def _close_sse() -> None:
            await context.__aexit__(None, None, None)

        return AsyncAgentStream(
            response.aiter_text(), close=_close_sse, strict_sequence=strict_sequence
        )

    async def verify_credential(self) -> bool:
        """Confirm the configured credential is accepted, cheaply."""

        from ._errors import AuthenticationError

        if not self.is_authenticated:
            raise EventiumConfigError(
                f"No credential configured: pass api_key= or set {_base.ENV_API_KEY}"
            )
        try:
            await self.request("GET", "/api/me/scopes")
        except AuthenticationError:
            return False
        return True
