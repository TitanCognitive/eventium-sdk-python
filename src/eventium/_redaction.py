"""Secret redaction for logs, reprs and exception text.

Everything a caller might print goes through here. The rule is that a secret
is redacted *by where it appears*, not by trying to recognise it: an
allow-list of header names and body fields is a fixed, auditable set, whereas
a pattern that tries to spot "things that look like keys" fails open the first
time the format changes.

The only pattern-based rule is :func:`mask`, used on values already known to
be credentials, and it keeps a short prefix so two different keys are still
distinguishable in a log without either being usable.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, Mapping

__all__ = ["mask", "redact_headers", "redact_body", "REDACTED"]

REDACTED = "[REDACTED]"

#: Header names whose value is a credential. Compared case-insensitively.
SECRET_HEADERS = frozenset(
    {
        "authorization",
        "x-api-key",
        "x-sandbox-secret",
        "cookie",
        "set-cookie",
        "x-csrf-token",
        "proxy-authorization",
    }
)

#: Request/response body keys whose value is a credential or a bearer-equivalent.
SECRET_BODY_KEYS = frozenset(
    {
        "key",
        "api_key",
        "apikey",
        "secret",
        "client_secret",
        "signing_secret",
        "password",
        "new_password",
        "token",
        "access_token",
        "refresh_token",
        "id_token",
        "authorization",
        "session",
    }
)


def mask(value: Any, *, keep: int = 4) -> str:
    """Render a known credential as a short, non-reusable fingerprint.

    ``evk_live_abcdef...`` becomes ``evk_...[redacted, len=24]``. The length is
    kept because "the key I configured is 0 characters long" is the single most
    common cause of a 401, and it cannot be read off a fully blanked value.
    """

    if value is None:
        return REDACTED
    text = str(value)
    if not text:
        return "[empty]"
    prefix = text[:keep] if len(text) > keep else ""
    if prefix:
        return f"{prefix}...[redacted, len={len(text)}]"
    return f"[redacted, len={len(text)}]"


def redact_headers(headers: Mapping[str, Any]) -> Dict[str, str]:
    """Copy ``headers`` with every credential-bearing value replaced."""

    out: Dict[str, str] = {}
    for name, value in headers.items():
        if str(name).lower() in SECRET_HEADERS:
            out[str(name)] = mask(value)
        else:
            out[str(name)] = str(value)
    return out


def redact_body(value: Any, *, _depth: int = 0) -> Any:
    """Recursively copy ``value`` with credential-bearing fields replaced.

    Depth is bounded so a self-referential structure cannot turn a log call
    into a hang, and the bound is reported rather than silently truncating.
    """

    if _depth > 6:
        return "[truncated: nesting depth]"
    if isinstance(value, Mapping):
        out: Dict[str, Any] = {}
        for key, item in value.items():
            if str(key).lower() in SECRET_BODY_KEYS:
                out[str(key)] = mask(item)
            else:
                out[str(key)] = redact_body(item, _depth=_depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [redact_body(item, _depth=_depth + 1) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, Iterable):  # pragma: no cover - exotic iterables
        return f"[{type(value).__name__}]"
    return value
