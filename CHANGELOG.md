# Changelog

All notable changes to the `eventium` Python package are recorded here. The
format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and
this package follows [Semantic Versioning](https://semver.org/).

Two things version independently and both are recorded in each entry: the
**package version**, which is what `pip` installs, and the **contract
version** (`info.version` in the published OpenAPI document), which is the API
surface the release was built and tested against. A contract change that adds
operations is a minor release here; one that removes or changes an operation
is a major release, because it breaks callers.

## [Unreleased]

## [0.1.4] - 2026-12-10

Package version **0.1.4**. Contract version **2026-12-10.1**, pinned in the wheel
at `eventium/contract/openapi.json`.

### Fixed

- **The source distribution is published again.** 0.1.3 shipped a wheel only. That
  removed an internal verification record from the sdist by removing the sdist,
  which also left consumers without a source distribution -- an accidental
  packaging regression, not a decision. The sdist now excludes `/docs/evidence`
  and `__pycache__` while still including `/docs`, so the examples and the support
  matrix ship and the verification record does not.

### Changed

- Contract re-pinned to `2026-12-10.1`. It carries the same path set as the
  previously pinned document, so no operation was added or removed; the support
  matrix records which of its rows were re-measured and which were not.
- Two comments and one test fixture no longer name internal engineering
  artifacts. No behaviour change: the fixture value is not asserted on.

### Note on 0.1.1 - 0.1.3

Those three versions were published and are on PyPI, but no entries for them were
recorded here. They are deliberately not reconstructed after the fact: an invented
changelog entry is worse than a missing one. 0.1.0 is yanked.

## [0.1.0] — 2026-11-11

First release. Contract version **2026-08-11**, pinned in the wheel at
`eventium/contract/openapi.json`
(sha256 `f4cef80a67595687de1630766394cfa4f6c79d3467a40513722b20dc64d380fb`).

### Added

- `Eventium` (synchronous) and `AsyncEventium` (asynchronous) clients with
  identical namespaces, method names, arguments, models and exceptions.
- Coverage of all 39 operations in the published developer contract that are
  reachable with a server-to-server credential, across twelve namespaces:
  `health`, `platform`, `me`, `api_keys`, `webhooks` (with
  `webhooks.endpoints`), `chat` (with `chat.threads`), `mcp.tools`, `skills`,
  `marketplace`, `documents`, `media`, `workspaces`.
- Typed response models that preserve unknown fields in `Model.raw`, so a
  gateway release cannot make a field unreachable until the SDK catches up.
- A structured exception hierarchy that normalises all three error dialects
  the gateway emits — the canonical `eventium.error.v1` envelope, the
  credential layer's flat `{"error": "..."}`, and Werkzeug's routing error —
  into one set of attributes (`code`, `retryable`, `retryable_stated`,
  `request_id`, `details`, `capability`).
- NDJSON streaming for `POST /api/chat/stream` with `Last-Event-ID`
  resumption, client-side cancellation by closing the stream, out-of-order
  sequence detection, and a truncated-stream error so a 200 is never mistaken
  for a completed turn.
- Bounded retries with exponential backoff and full jitter, honouring
  `Retry-After`. Non-idempotent requests are retried only on an explicit
  server `retryable: true` or a caller-supplied `idempotency_key`.
- Per-phase timeouts (`connect`, `read`, `write`, `pool`).
- Secret redaction across logging, `repr()` and exception text, by an
  allow-list of header and body field names rather than by pattern matching.
- Security defaults that are enforced rather than advised: no credential over
  plaintext `http://` outside localhost; redirects off by default and never
  followed cross-origin while holding a credential; a credential in
  `default_headers` refused; a plaintext public webhook destination refused.
- `contract_snapshot()` / `contract_version()`, and
  `scripts/check_contract_drift.py` to compare the pinned contract against
  the live one (exit `0` no drift, `1` additive, `2` breaking).
- Documentation: `README.md`, `docs/API-SUPPORT-MATRIX.md` (per-family support
  status with evidence), `docs/MCP.md`, `docs/SECURITY.md`,
  `docs/MAINTENANCE.md`, and `docs/examples/` whose examples are executed by
  the test suite rather than only displayed.

### Known limitations

These are properties of the platform contract as of this release, not defects
in the library. Each is recorded with its evidence in
`docs/API-SUPPORT-MATRIX.md`.

- **No project collection.** The contract publishes no `/projects` operation.
  Project and workspace discovery goes through `client.me.scopes()`. A
  `/v1/projects` route is registered on the gateway but unpublished, so this
  SDK does not call it.
- **No cursor pagination.** The only paging control in the whole published
  contract is `limit` on `GET /api/webhooks/deliveries`.
- **No published idempotency semantics.** The gateway honours
  `Idempotency-Key` on its upload path, and the header is accepted, but no
  published operation documents idempotent replay. `idempotency_key` is
  forwarded and used by the SDK's own retry decision; it is not a server
  guarantee.
- **Nova, Orion, Forge, Apex, Pilot, Aurora and Atlas have no dedicated
  published operations.** They are reachable only through the generic chat,
  document, marketplace and workspace operations this SDK wraps.
- **A non-sandbox API key currently cannot call the public API.** It fails a
  plan-limits gate with `503` before reaching any handler, because
  `atlas_plan_limits` holds no rows. That is an owner-side commercial
  decision, and it is why this release's live verification covers the
  unauthenticated and authentication-failure paths but not an authorised
  round trip.

<!-- No published changelog page exists, so there is nothing to link to. This
     file ships in the sdist and is the changelog. -->
