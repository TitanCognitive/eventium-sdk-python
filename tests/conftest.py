"""Shared fixtures.

The offline suite talks to an in-process mock transport, never the network.
Two properties make the mock worth trusting:

* Its routes are **checked against the pinned contract** at construction
  time (:class:`MockGateway` refuses a route whose path is not published), so
  a test cannot pass against an operation Eventium does not actually offer.
* Its error bodies are **the three dialects observed live on 2026-11-11**,
  copied from `docs/evidence/live-verification-20261111.json`, not invented.

Anything that needs a real round trip is marked ``live`` and skips itself
without a credential.
"""

from __future__ import annotations

import json
import os
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx
import pytest

import eventium

CONTRACT = eventium.contract_snapshot()
CONTRACT_PATHS = set(CONTRACT["paths"])

#: Recorded live on 2026-11-11 against api.eventium.ai. The credential layer
#: answers before any handler runs, so it never uses the canonical envelope.
LIVE_401_NO_CREDENTIAL = {"error": "Missing bearer token or API key"}
LIVE_401_BAD_KEY = {"error": "Invalid API key"}
LIVE_405_UNROUTED = {
    "code": 405,
    "message": "The method is not allowed for the requested URL.",
    "response": "ERROR",
}


def canonical_error(
    code: str,
    message: str,
    *,
    retryable: bool = False,
    request_id: str = "11111111-2222-3333-4444-555555555555",
    details: Optional[Dict[str, Any]] = None,
    capability: Optional[str] = None,
) -> Dict[str, Any]:
    """Build an ``eventium.error.v1`` envelope exactly as the gateway does."""

    error: Dict[str, Any] = {
        "schema_version": "eventium.error.v1",
        "code": code,
        "message": message,
        "retryable": retryable,
        "request_id": request_id,
        "details": details or {},
    }
    if capability:
        error["capability"] = capability
    return {"error": error}


class RecordedRequest:
    """One request the mock received, kept for assertions."""

    def __init__(self, request: httpx.Request) -> None:
        self.method = request.method
        self.url = str(request.url)
        self.path = request.url.path
        self.query = dict(request.url.params)
        self.headers = dict(request.headers)
        raw = request.content
        self.body_bytes = raw
        try:
            self.body: Any = json.loads(raw) if raw else None
        except ValueError:
            self.body = None

    def __repr__(self) -> str:  # pragma: no cover
        return f"<{self.method} {self.path}>"


class MockGateway:
    """A contract-checked mock of the Eventium gateway."""

    def __init__(self, *, enforce_contract: bool = True) -> None:
        self.requests: List[RecordedRequest] = []
        self._routes: Dict[Tuple[str, str], Callable[[httpx.Request], httpx.Response]] = {}
        self._enforce = enforce_contract

    # -- route registration -------------------------------------------

    def route(
        self,
        method: str,
        path: str,
        *,
        status: int = 200,
        json_body: Any = None,
        text: Optional[str] = None,
        headers: Optional[Dict[str, str]] = None,
        contract_path: Optional[str] = None,
    ) -> None:
        """Register a fixed response.

        ``contract_path`` is the templated contract path when ``path`` carries
        a concrete id, e.g. ``/api/api-keys/abc`` ->
        ``/api/api-keys/{key_id}``.
        """

        self._assert_published(contract_path or path)

        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                status,
                json=json_body,
                text=text,
                headers=headers or {},
            )

        self._routes[(method.upper(), path)] = handler

    def route_sequence(
        self,
        method: str,
        path: str,
        responses: List[Tuple[int, Any]],
        *,
        headers_per_response: Optional[List[Dict[str, str]]] = None,
        contract_path: Optional[str] = None,
    ) -> None:
        """Register responses consumed one per call, last one repeating.

        Used by the retry tests: "fail, fail, then succeed" is the only way to
        prove a retry actually happened rather than being configured.
        """

        self._assert_published(contract_path or path)
        state = {"index": 0}

        def handler(_request: httpx.Request) -> httpx.Response:
            index = min(state["index"], len(responses) - 1)
            status, body = responses[index]
            extra: Dict[str, str] = {}
            if headers_per_response and index < len(headers_per_response):
                extra = headers_per_response[index]
            state["index"] += 1
            return httpx.Response(status, json=body, headers=extra)

        self._routes[(method.upper(), path)] = handler

    def route_handler(
        self,
        method: str,
        path: str,
        handler: Callable[[httpx.Request], httpx.Response],
        *,
        contract_path: Optional[str] = None,
    ) -> None:
        self._assert_published(contract_path or path)
        self._routes[(method.upper(), path)] = handler

    def _assert_published(self, path: str) -> None:
        if not self._enforce:
            return
        if path not in CONTRACT_PATHS:
            raise AssertionError(
                f"{path!r} is not in the pinned Eventium contract; a test must not "
                "assert behaviour for an unpublished operation"
            )

    # -- transports ----------------------------------------------------

    def _dispatch(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(RecordedRequest(request))
        handler = self._routes.get((request.method.upper(), request.url.path))
        if handler is None:
            # Mirrors the real gateway: an unrouted path is 405, not 404.
            return httpx.Response(405, json=LIVE_405_UNROUTED)
        return handler(request)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._dispatch)

    # -- assertions ----------------------------------------------------

    @property
    def last(self) -> RecordedRequest:
        assert self.requests, "no request was recorded"
        return self.requests[-1]

    def count(self, method: str, path: str) -> int:
        return sum(
            1
            for r in self.requests
            if r.method == method.upper() and r.path == path
        )


@pytest.fixture
def gateway() -> MockGateway:
    return MockGateway()


@pytest.fixture
def client(gateway: MockGateway):
    with eventium.Eventium(
        api_key="evk_test_key_not_a_real_credential",
        base_url="https://api.eventium.test",
        transport=gateway.transport(),
        max_retries=0,
    ) as sync_client:
        yield sync_client


@pytest.fixture
def retrying_client(gateway: MockGateway):
    """A client with retries on and a backoff short enough for a test."""

    policy = eventium.RetryPolicy(
        max_retries=3, initial_backoff=0.001, max_backoff=0.002, max_retry_after=0.01
    )
    with eventium.Eventium(
        api_key="evk_test_key_not_a_real_credential",
        base_url="https://api.eventium.test",
        transport=gateway.transport(),
        retry=policy,
    ) as sync_client:
        yield sync_client


@pytest.fixture
def async_client(gateway: MockGateway):
    return eventium.AsyncEventium(
        api_key="evk_test_key_not_a_real_credential",
        base_url="https://api.eventium.test",
        transport=gateway.transport(),
        max_retries=0,
    )


# -- live-test support -------------------------------------------------

LIVE_BASE_URL = os.environ.get("EVENTIUM_LIVE_BASE_URL", "https://api.eventium.ai")


@pytest.fixture(scope="session")
def live_base_url() -> str:
    return LIVE_BASE_URL


@pytest.fixture(scope="session")
def live_api_key() -> str:
    key = os.environ.get("EVENTIUM_API_KEY", "").strip()
    if not key:
        pytest.skip(
            "EVENTIUM_API_KEY is not set; authorised live checks need a real "
            "credential and this suite will not fake one"
        )
    return key
