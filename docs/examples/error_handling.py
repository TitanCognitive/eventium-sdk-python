"""Handling every failure class the gateway produces.

The rule: branch on ``exc.code``, never on ``exc.message``. Prose changes
between releases and is not part of any contract; the code is.

The second rule, and the one that is easy to get wrong: a ``503`` from
Eventium is not automatically transient. The gateway uses it both for ordinary
unavailability *and* for fail-closed dependency gates -- a missing plan-limits
row answers ``503`` and will answer ``503`` forever. ``exc.retryable_stated``
tells you whether the server made a statement about it or the SDK inferred
one from the status code.
"""

from __future__ import annotations

import os

from eventium import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    ConflictError,
    Eventium,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
    ServerError,
    ServiceUnavailableError,
    UnprocessableEntityError,
)


def classify(exc: Exception) -> str:
    """Map a failure to the action a caller should take."""

    if isinstance(exc, AuthenticationError):
        return "fix-credential"
    if isinstance(exc, PermissionDeniedError):
        # Three different causes, distinguished by code, not by status:
        # a narrow key scope, a project the caller is not in, or a plan gate.
        if exc.code == "SUBSCRIPTION_REQUIRED":
            return "upgrade-plan"
        if exc.capability:
            return "widen-key-scope"
        return "check-membership"
    if isinstance(exc, NotFoundError):
        return "check-identifier"
    if isinstance(exc, ConflictError):
        return "reconcile-state"
    if isinstance(exc, (BadRequestError, UnprocessableEntityError)):
        return "fix-request"
    if isinstance(exc, RateLimitError):
        return "back-off"
    if isinstance(exc, ServiceUnavailableError):
        # The distinction that matters.
        if exc.retryable_stated and not exc.retryable:
            return "escalate-dependency-gate"
        return "retry-later"
    if isinstance(exc, ServerError):
        return "retry-later"
    if isinstance(exc, APITimeoutError):
        return "retry-or-raise-timeout"
    if isinstance(exc, APIConnectionError):
        return "check-network"
    if isinstance(exc, APIStatusError):
        return "inspect"
    raise exc


def run(client: Eventium) -> dict:
    outcomes = {}
    try:
        client.documents.ingest(content="Helios ships in March")
        outcomes["ingest"] = "ok"
    except APIStatusError as exc:
        print(
            "ingest failed:",
            "status", exc.status_code,
            "code", exc.code,
            "retryable", exc.retryable,
            "stated", exc.retryable_stated,
            "request_id", exc.request_id,
        )
        # request_id is what Eventium support needs to find the call. Log it.
        outcomes["ingest"] = classify(exc)
    except (APIConnectionError, APITimeoutError) as exc:
        outcomes["ingest"] = classify(exc)
    return outcomes


def main() -> None:
    with Eventium(api_key=os.environ.get("EVENTIUM_API_KEY")) as client:
        print(run(client))


if __name__ == "__main__":
    main()
