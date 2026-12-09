"""Exceptions raised by the Eventium SDK.

The gateway speaks three different error dialects, and a client that only
understands one of them reports the other two as "unknown error":

* ``eventium.error.v1`` -- the canonical envelope
  (``{"error": {"schema_version", "code", "message", "retryable",
  "request_id", "details"}}``), emitted by application handlers.
* A flat ``{"error": "Invalid API key"}``, emitted by the credential layer
  *before* a handler runs. Observed live on 2026-11-11 for every 401.
* Werkzeug's own ``{"code": 405, "message": ...}`` for a path the gateway does
  not route at all.

:func:`error_from_response` normalises all three, so ``exc.code`` and
``exc.retryable`` mean the same thing wherever the error came from.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Mapping, Optional

__all__ = [
    "EventiumError",
    "EventiumConfigError",
    "APIConnectionError",
    "APITimeoutError",
    "APIResponseValidationError",
    "StreamError",
    "APIStatusError",
    "UnexpectedRedirectError",
    "BadRequestError",
    "AuthenticationError",
    "PermissionDeniedError",
    "NotFoundError",
    "ConflictError",
    "UnprocessableEntityError",
    "RateLimitError",
    "ServerError",
    "ServiceUnavailableError",
]


class EventiumError(Exception):
    """Base class for every error this library raises."""


class EventiumConfigError(EventiumError):
    """The client was constructed with an unusable configuration.

    Raised before any network call, so it never consumes a retry budget.
    """


class APIConnectionError(EventiumError):
    """The request never produced an HTTP response."""

    def __init__(self, message: str, *, request_info: str = "") -> None:
        super().__init__(message)
        self.request_info = request_info


class APITimeoutError(APIConnectionError):
    """The connect, write, read or pool timeout elapsed."""


class APIResponseValidationError(EventiumError):
    """A 2xx response could not be parsed as the contract describes."""

    def __init__(self, message: str, *, body: Optional[str] = None) -> None:
        super().__init__(message)
        self.body = body


class StreamError(EventiumError):
    """A streaming response failed after the HTTP status was already 200.

    A stream that carries a terminal ``error`` event, or that ends without the
    ``done`` event the contract requires, is a failure even though the status
    line said success.
    """

    def __init__(
        self,
        message: str,
        *,
        code: str = "",
        request_id: str = "",
        details: Optional[Mapping[str, Any]] = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.request_id = request_id
        self.details = dict(details or {})
        self.retryable = bool(retryable)


class APIStatusError(EventiumError):
    """The gateway answered with a non-2xx status.

    Attributes mirror the canonical error envelope. When the response did not
    use that envelope the fields are filled in as faithfully as the body
    allows: ``code`` falls back to a synthetic ``HTTP_<status>``, and
    ``retryable`` to the SDK's own judgement from the status code -- never to a
    guess dressed up as a server statement. :attr:`retryable_stated` records
    whether the server actually said so.
    """

    status_code: int = 0

    def __init__(
        self,
        message: str,
        *,
        status_code: int,
        code: str = "",
        retryable: bool = False,
        retryable_stated: bool = False,
        request_id: str = "",
        details: Optional[Mapping[str, Any]] = None,
        capability: str = "",
        headers: Optional[Mapping[str, str]] = None,
        body: Optional[str] = None,
        retry_after: Optional[float] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = int(status_code)
        self.code = code or f"HTTP_{int(status_code)}"
        self.retryable = bool(retryable)
        self.retryable_stated = bool(retryable_stated)
        self.request_id = request_id
        self.details: Dict[str, Any] = dict(details or {})
        self.capability = capability
        self.headers: Dict[str, str] = dict(headers or {})
        self.body = body
        self.retry_after = retry_after

    def __str__(self) -> str:  # pragma: no cover - formatting only
        text = f"[{self.status_code} {self.code}] {self.message}"
        if self.request_id:
            text += f" (request_id={self.request_id})"
        return text


class UnexpectedRedirectError(APIStatusError):
    """A 3xx that the client did not follow.

    A redirect is never data, so returning its empty body as a response would
    surface later as an unrelated parse failure. Raising here says what
    actually happened and where the gateway wanted to send the request.
    """

    status_code = 302


class BadRequestError(APIStatusError):
    status_code = 400


class AuthenticationError(APIStatusError):
    """401 -- the credential is missing, malformed, expired or unknown."""

    status_code = 401


class PermissionDeniedError(APIStatusError):
    """403 -- the credential is valid but not entitled to this operation.

    Covers a key whose scopes do not cover the operation, a workspace or
    project the caller is not a member of, and a plan-level entitlement gate.
    ``code`` and ``capability`` distinguish them; branch on those, not on the
    human-readable message.
    """

    status_code = 403


class NotFoundError(APIStatusError):
    status_code = 404


class ConflictError(APIStatusError):
    status_code = 409


class UnprocessableEntityError(APIStatusError):
    status_code = 422


class RateLimitError(APIStatusError):
    """429 -- :attr:`retry_after` carries the server's own wait, in seconds."""

    status_code = 429


class ServerError(APIStatusError):
    status_code = 500


class ServiceUnavailableError(ServerError):
    """503 -- the gateway is up but a dependency it needs is not.

    Eventium uses 503 for fail-closed dependency gates as well as for ordinary
    unavailability, so a 503 is not automatically transient. Trust
    :attr:`retryable` when :attr:`retryable_stated` is true.
    """

    status_code = 503


_BY_STATUS = {
    400: BadRequestError,
    401: AuthenticationError,
    403: PermissionDeniedError,
    404: NotFoundError,
    409: ConflictError,
    422: UnprocessableEntityError,
    429: RateLimitError,
    503: ServiceUnavailableError,
}

#: Statuses the SDK treats as transient when the server says nothing either way.
RETRYABLE_STATUSES = frozenset({408, 425, 429, 500, 502, 503, 504})

#: A machine-readable error code, as distinct from a human sentence.
#:
#: The gateway's top-level ``reason`` field is OVERLOADED. Measured across the
#: backend, it carries both machine codes (``atlas_entitlement_absent``,
#: ``json_body_too_large``, ``authority_revoked``) and prose (``Daily limit
#: reached``, ``Heuristic fallback route.``, ``trigger not matched``). Only the
#: first kind may be presented as ``exc.code``, which consumers branch on.
#:
#: This is the same distinction the reader already enforces for Werkzeug's
#: numeric ``code``: a value being present in a code-shaped field does not make
#: it a code. Prose is preserved under ``details["reason"]`` instead of being
#: discarded, so nothing the server said is lost either way.
_MACHINE_CODE = re.compile(r"^[a-z][a-z0-9_]*$")


def _class_for(status: int) -> type:
    cls = _BY_STATUS.get(status)
    if cls is not None:
        return cls
    if 300 <= status < 400:
        return UnexpectedRedirectError
    if 500 <= status < 600:
        return ServerError
    return APIStatusError


def parse_retry_after(raw: Optional[str]) -> Optional[float]:
    """Parse ``Retry-After``; delta-seconds only.

    The HTTP-date form is deliberately not honoured: acting on an absolute
    timestamp means trusting the client clock, and a skewed clock turns a
    polite wait into either a hot loop or a hang.
    """

    if not raw:
        return None
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        return None
    if value < 0:
        return None
    return value


def error_from_response(
    status: int,
    headers: Mapping[str, str],
    payload: Any,
    raw_body: Optional[str],
) -> APIStatusError:
    """Build the right exception for a non-2xx response."""

    code = ""
    message = ""
    details: Dict[str, Any] = {}
    capability = ""
    request_id = str(headers.get("X-Request-Id") or headers.get("x-request-id") or "")
    retryable = status in RETRYABLE_STATUSES
    retryable_stated = False

    if isinstance(payload, Mapping):
        err = payload.get("error")
        if isinstance(err, Mapping):
            # Canonical eventium.error.v1 envelope.
            code = str(err.get("code") or "")
            message = str(err.get("message") or "")
            if isinstance(err.get("retryable"), bool):
                retryable = bool(err["retryable"])
                retryable_stated = True
            request_id = str(err.get("request_id") or request_id)
            if isinstance(err.get("details"), Mapping):
                details = dict(err["details"])
            capability = str(err.get("capability") or "")
        elif isinstance(err, str):
            # Credential-layer dialect: {"error": "Invalid API key"}.
            message = err
        if not message:
            for key in ("message", "detail", "error_description"):
                value = payload.get(key)
                if isinstance(value, str) and value:
                    message = value
                    break
        if not code:
            value = payload.get("code")
            # Werkzeug puts the numeric status in "code"; that is not a
            # machine-readable error code and must not be presented as one.
            if isinstance(value, str) and value:
                code = value
        # The FLAT dialect puts the machine-readable fields BESIDE `error`
        # rather than inside it, so a string `error` does not mean the response
        # carried no structure. `reason` is the gateway's other spelling of
        # `code` -- but only when it holds a code; see _MACHINE_CODE.
        reason = payload.get("reason")
        if isinstance(reason, str) and reason:
            if not code and _MACHINE_CODE.match(reason):
                code = reason
            else:
                # Either `code` already won, or this reason is a human
                # sentence. Keep it rather than drop it: the server said it.
                details.setdefault("reason", reason)
        # A stated `retryable` must beat the SDK's own guess from the status,
        # wherever the server put it. Only the canonical envelope's nested copy
        # was being read, so a flat `"retryable": false` on a 503 -- a status
        # this client considers retryable -- was silently inverted.
        if not retryable_stated and isinstance(payload.get("retryable"), bool):
            retryable = bool(payload["retryable"])
            retryable_stated = True
        detail = payload.get("detail")
        if isinstance(detail, str) and detail and detail != message:
            details.setdefault("detail", detail)

    if not message and 300 <= status < 400:
        location = headers.get("Location") or headers.get("location") or "(no Location)"
        message = (
            f"the gateway answered {status} and this client does not follow that "
            f"redirect; Location was {location!r}"
        )
        code = code or "UNEXPECTED_REDIRECT"
    if not message:
        message = (raw_body or "").strip()[:500] or f"HTTP {status}"

    retry_after = parse_retry_after(
        headers.get("Retry-After") or headers.get("retry-after")
    )
    cls = _class_for(status)
    return cls(
        message,
        status_code=status,
        code=code,
        retryable=retryable,
        retryable_stated=retryable_stated,
        request_id=request_id,
        details=details,
        capability=capability,
        headers=dict(headers),
        body=raw_body,
        retry_after=retry_after,
    )
