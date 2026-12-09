"""Configuration, request construction and the retry policy.

Everything in here is transport-agnostic so the synchronous and asynchronous
clients make the same decisions. Only the ``await`` differs between them;
if the retry rule lived in each client it would drift between them.
"""

from __future__ import annotations

import logging
import os
import random
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Mapping, Optional, Tuple
from urllib.parse import urlparse

from ._errors import (
    RETRYABLE_STATUSES,
    APIStatusError,
    EventiumConfigError,
)
from ._redaction import mask, redact_body, redact_headers
from ._version import __version__

logger = logging.getLogger("eventium")

DEFAULT_BASE_URL = "https://api.eventium.ai"

#: Environment variables read when the corresponding argument is omitted.
ENV_API_KEY = "EVENTIUM_API_KEY"
ENV_BEARER_TOKEN = "EVENTIUM_BEARER_TOKEN"  # noqa: S105 - a variable name, not a secret
ENV_BASE_URL = "EVENTIUM_BASE_URL"

#: HTTP methods that may be replayed without the server observing a second
#: effect. A retry of anything else needs separate justification -- see
#: :func:`should_retry_status`.
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

#: Hosts for which a plaintext ``http://`` base URL is accepted. Anywhere else,
#: sending a credential without TLS is refused rather than warned about.
LOCAL_HOSTS = frozenset(
    {"localhost", "127.0.0.1", "::1", "[::1]", "0.0.0.0"}  # noqa: S104 - compared against, never bound
)


@dataclass(frozen=True)
class Timeout:
    """Per-phase timeouts, in seconds.

    Split by phase because one number cannot express what callers need: a
    chat stream may legitimately stay open for minutes while a connect that
    takes more than a few seconds is already a failure.
    """

    connect: float = 10.0
    read: float = 60.0
    write: float = 30.0
    pool: float = 10.0

    @classmethod
    def coerce(cls, value: Any) -> "Timeout":
        if value is None:
            return cls()
        if isinstance(value, Timeout):
            return value
        if isinstance(value, (int, float)):
            seconds = float(value)
            if seconds <= 0:
                raise EventiumConfigError("timeout must be greater than 0")
            return cls(
                connect=min(seconds, 10.0),
                read=seconds,
                write=seconds,
                pool=min(seconds, 10.0),
            )
        raise EventiumConfigError(
            "timeout must be a number of seconds or a Timeout instance, "
            f"received {type(value).__name__}"
        )


@dataclass(frozen=True)
class RetryPolicy:
    """Bounded retries with exponential backoff and full jitter.

    Full jitter (``sleep = uniform(0, backoff)``) rather than equal jitter:
    with many clients retrying the same outage, the uniform draw is what
    actually spreads the second wave out instead of merely blurring it.
    """

    max_retries: int = 2
    initial_backoff: float = 0.5
    max_backoff: float = 8.0
    #: A server ``Retry-After`` longer than this is treated as "do not retry
    #: within this call" rather than silently blocking the caller's thread.
    max_retry_after: float = 30.0

    def __post_init__(self) -> None:
        if self.max_retries < 0:
            raise EventiumConfigError("max_retries must be >= 0")
        if self.initial_backoff <= 0 or self.max_backoff <= 0:
            raise EventiumConfigError("backoff values must be greater than 0")

    def sleep_seconds(self, attempt: int, retry_after: Optional[float] = None) -> float:
        """How long to wait before attempt ``attempt`` (0-based retry index)."""

        if retry_after is not None and retry_after <= self.max_retry_after:
            return retry_after
        ceiling = min(self.max_backoff, self.initial_backoff * (2 ** attempt))
        return random.uniform(0.0, ceiling)


@dataclass
class ClientOptions:
    """Resolved client configuration."""

    base_url: str = DEFAULT_BASE_URL
    api_key: Optional[str] = field(default=None, repr=False)
    bearer_token: Optional[str] = field(default=None, repr=False)
    timeout: Timeout = field(default_factory=Timeout)
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    default_headers: Dict[str, str] = field(default_factory=dict)
    follow_redirects: bool = False
    user_agent: str = ""

    def __repr__(self) -> str:
        key = mask(self.api_key) if self.api_key else None
        bearer = mask(self.bearer_token) if self.bearer_token else None
        return (
            f"ClientOptions(base_url={self.base_url!r}, api_key={key}, "
            f"bearer_token={bearer}, timeout={self.timeout!r}, "
            f"retry={self.retry!r}, follow_redirects={self.follow_redirects!r})"
        )


def resolve_options(
    *,
    api_key: Optional[str] = None,
    bearer_token: Optional[str] = None,
    base_url: Optional[str] = None,
    timeout: Any = None,
    max_retries: Optional[int] = None,
    retry: Optional[RetryPolicy] = None,
    default_headers: Optional[Mapping[str, str]] = None,
    follow_redirects: bool = False,
    environ: Optional[Mapping[str, str]] = None,
) -> ClientOptions:
    """Resolve explicit arguments against the environment, and validate.

    Explicit arguments win over environment variables, so a process that
    exports ``EVENTIUM_API_KEY`` for one purpose can still construct a client
    for another credential without unsetting it.
    """

    env = os.environ if environ is None else environ

    resolved_key = _clean(api_key) or _clean(env.get(ENV_API_KEY))
    resolved_bearer = _clean(bearer_token) or _clean(env.get(ENV_BEARER_TOKEN))
    resolved_base = _clean(base_url) or _clean(env.get(ENV_BASE_URL)) or DEFAULT_BASE_URL

    if resolved_key and resolved_bearer:
        raise EventiumConfigError(
            "Pass either api_key or bearer_token, not both: the gateway accepts "
            "one credential per request and sending two makes which one "
            "authorised the call unanswerable from the client side."
        )

    if resolved_bearer:
        # MEASURED DEAD, not deprecated in principle. Production, three arms,
        # invalid credentials only -- so no key material was needed and each
        # arm identifies which branch answered:
        #
        #   no credential   401  "Missing bearer token or API key"
        #   X-Api-Key only  401  "Invalid API key"
        #   Bearer only     401  "Bearer compatibility has expired.
        #                         Exchange it through /api/auth/session."
        #
        # `app.py` refuses the header unless
        # `canonical.config.compatibility_active()`, which is
        # `bearer_compatibility_enabled AND sunset > now` -- date-based, and
        # past. So this credential 401s whatever its value.
        #
        # The published contract agrees, which is how it surfaced: re-pinning
        # an 8-day-stale snapshot moved `securitySchemes` from
        # ["ApiKeyAuth", "BearerAuth"] to ["ApiKeyAuth"], and
        # BearerAuth-declaring operations from 1 to 0.
        #
        # Raising here rather than letting the first request 401 is the whole
        # value: the mistake is in the configuration, and a stale
        # EVENTIUM_BEARER_TOKEN in an environment otherwise yields an opaque
        # 401 on every call with nothing pointing at the cause.
        raise EventiumConfigError(
            "bearer_token is no longer accepted by the gateway: it answers "
            "401 'Bearer compatibility has expired. Exchange it through "
            "/api/auth/session.', and the published contract no longer "
            "declares BearerAuth. Use api_key= (sent as X-Api-Key), or "
            "exchange the token at POST /api/auth/session for a browser "
            "session. If this came from the environment, unset "
            + ENV_BEARER_TOKEN
            + "."
        )

    normalised_base = _normalise_base_url(resolved_base)
    _assert_transport_is_safe(normalised_base, bool(resolved_key or resolved_bearer))

    if retry is not None and max_retries is not None:
        raise EventiumConfigError("Pass either max_retries or retry, not both")
    policy = retry or RetryPolicy()
    if max_retries is not None:
        policy = RetryPolicy(
            max_retries=int(max_retries),
            initial_backoff=policy.initial_backoff,
            max_backoff=policy.max_backoff,
            max_retry_after=policy.max_retry_after,
        )

    headers: Dict[str, str] = {}
    for name, value in (default_headers or {}).items():
        lowered = str(name).lower()
        if lowered in {"x-api-key", "authorization"}:
            raise EventiumConfigError(
                "Set the credential with api_key= or bearer_token=, not through "
                "default_headers: a credential passed as a header bypasses "
                "redaction and the transport-safety check."
            )
        headers[str(name)] = str(value)

    return ClientOptions(
        base_url=normalised_base,
        api_key=resolved_key,
        bearer_token=resolved_bearer,
        timeout=Timeout.coerce(timeout),
        retry=policy,
        default_headers=headers,
        follow_redirects=bool(follow_redirects),
        user_agent=default_user_agent(),
    )


def _clean(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _normalise_base_url(value: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"}:
        raise EventiumConfigError(
            f"base_url must be an http(s) URL, received {value!r}"
        )
    if not parsed.netloc:
        raise EventiumConfigError(f"base_url must include a host, received {value!r}")
    if parsed.query or parsed.fragment:
        raise EventiumConfigError("base_url must not carry a query string or fragment")
    return value.rstrip("/")


def _assert_transport_is_safe(base_url: str, has_credential: bool) -> None:
    parsed = urlparse(base_url)
    if parsed.scheme == "https" or not has_credential:
        return
    host = (parsed.hostname or "").lower()
    if host in LOCAL_HOSTS:
        return
    raise EventiumConfigError(
        "Refusing to send an Eventium credential over plaintext http:// to "
        f"{host or base_url!r}. Use https://, or point base_url at localhost for a local "
        "gateway."
    )


def default_user_agent() -> str:
    import platform

    return f"eventium-python/{__version__} (python {platform.python_version()})"


def build_headers(
    options: ClientOptions,
    *,
    extra: Optional[Mapping[str, str]] = None,
    idempotency_key: Optional[str] = None,
    request_id: Optional[str] = None,
    accept: str = "application/json",
) -> Dict[str, str]:
    """Assemble the headers for one request."""

    headers: Dict[str, str] = {
        "Accept": accept,
        "User-Agent": options.user_agent or default_user_agent(),
    }
    headers.update(options.default_headers)
    if options.api_key:
        headers["X-Api-Key"] = options.api_key
    elif options.bearer_token:
        headers["Authorization"] = f"Bearer {options.bearer_token}"
    if idempotency_key:
        headers["Idempotency-Key"] = str(idempotency_key)
    if request_id:
        # The gateway echoes X-Request-ID into error envelopes, which is how a
        # caller correlates a failure with their own logs.
        headers["X-Request-ID"] = str(request_id)
    for name, value in (extra or {}).items():
        headers[str(name)] = str(value)
    return headers


def join_url(base_url: str, path: str) -> str:
    """Join ``path`` onto ``base_url`` without losing a base path segment.

    ``urljoin`` would discard one: ``urljoin("https://h/gw", "/api/health")``
    is ``https://h/api/health``. Paths in this SDK are always absolute
    gateway paths, so concatenation is both correct and predictable.
    """

    if not path.startswith("/"):
        path = "/" + path
    return base_url + path


def should_retry_status(
    error: APIStatusError,
    *,
    method: str,
    idempotency_key: Optional[str],
) -> bool:
    """Whether a failed request may be sent again.

    Three independent grounds, any one of which is enough:

    * the method is safe, so a replay cannot create a second effect;
    * the server set ``retryable: true`` in its own error envelope -- it is
      the only party that knows whether its handler had an effect before it
      failed;
    * the caller supplied an idempotency key, accepting that a replay is
      deduplicated server-side.

    Absent all three, a 503 on a ``POST`` is *not* retried: the request may
    well have been applied, and a silent duplicate is worse than an error the
    caller can see.
    """

    if error.status_code not in RETRYABLE_STATUSES and not error.retryable_stated:
        return False
    if not error.retryable:
        return False
    if method.upper() in SAFE_METHODS:
        return True
    if error.retryable_stated:
        return True
    return bool(idempotency_key)


def should_retry_connection(*, method: str, idempotency_key: Optional[str]) -> bool:
    """Whether a transport failure may be retried.

    A connection or read timeout does not say whether the server received and
    acted on the request, so the same rule as above applies minus the server's
    own statement, which by definition never arrived.
    """

    return method.upper() in SAFE_METHODS or bool(idempotency_key)


def sleep_sync(seconds: float) -> None:
    if seconds > 0:
        time.sleep(seconds)


def log_request(method: str, url: str, headers: Mapping[str, str], body: Any) -> None:
    """Log one outbound request at DEBUG, with every credential redacted."""

    if not logger.isEnabledFor(logging.DEBUG):
        return
    logger.debug(
        "eventium request method=%s url=%s headers=%s body=%s",
        method,
        url,
        redact_headers(headers),
        redact_body(body) if body is not None else None,
    )


def log_response(method: str, url: str, status: int, request_id: str) -> None:
    if not logger.isEnabledFor(logging.DEBUG):
        return
    logger.debug(
        "eventium response method=%s url=%s status=%s request_id=%s",
        method,
        url,
        status,
        request_id or "-",
    )


def log_retry(method: str, url: str, attempt: int, wait: float, reason: str) -> None:
    if not logger.isEnabledFor(logging.INFO):
        return
    logger.info(
        "eventium retry method=%s url=%s attempt=%s sleeping=%.2fs reason=%s",
        method,
        url,
        attempt,
        wait,
        reason,
    )


def prune(params: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """Drop ``None`` values so an omitted optional is not sent as ``"None"``."""

    if not params:
        return {}
    return {k: v for k, v in params.items() if v is not None}


def body_without_none(body: Optional[Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
    """Drop ``None`` values from a request body.

    ``None`` here means "the caller did not supply this", which is different
    from JSON ``null`` meaning "clear this field". Where the contract uses a
    nullable field, the resource method passes an explicit sentinel rather
    than relying on this helper.
    """

    if body is None:
        return None
    return {k: v for k, v in body.items() if v is not None}


def redirect_is_safe(origin: str, location: str) -> Tuple[bool, str]:
    """Whether a redirect may be followed while still carrying credentials.

    Returns ``(allowed, reason)``. A cross-origin redirect is never followed
    with the credential attached, because the destination is chosen by the
    response, not by the caller -- that is how an API key ends up in someone
    else's access log.
    """

    target = urlparse(location)
    if not target.scheme and not target.netloc:
        return True, "same-origin relative redirect"
    source = urlparse(origin)
    if (target.scheme, target.hostname, target.port) == (
        source.scheme,
        source.hostname,
        source.port,
    ):
        return True, "same-origin absolute redirect"
    return False, f"cross-origin redirect to {target.hostname or location!r}"
