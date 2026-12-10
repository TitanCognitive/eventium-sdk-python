# Security model of the Eventium Python SDK

Every item here is enforced in code and covered by a test in
`tests/test_security.py`. Documentation that is not enforced is a wish, so
where something is advice rather than a guarantee, it says so.

## Credentials

**Two credentials, one per request.** An API key goes in `X-Api-Key`; a user
bearer token goes in `Authorization: Bearer`. Passing both is refused at
construction, because the gateway accepts one credential per request and
sending two makes "which one authorised this call" unanswerable from the
client side.

**Never in a URL.** The credential is only ever a header. A key in a query
string lands in access logs, proxy logs, browser history and referrer headers.

**Never through `default_headers`.** Setting `X-Api-Key` or `Authorization`
there is refused, because that path bypasses both redaction and the
transport-safety check below.

**Never over plaintext.** A credential plus an `http://` base URL raises
`EventiumConfigError` before any request is sent. `localhost`, `127.0.0.1` and
`::1` are exempt so a local gateway still works.

**Not embedded anywhere.** The package contains no key, no secret and no
service-role credential. A test greps the installed package for key-shaped
strings and for `service_role` on every run.

## Secret redaction

Redaction is by an **allow-list of header names and body field names**, not by
pattern matching. A pattern that tries to recognise "things that look like
secrets" fails open the first time a format changes; a fixed list of names is
auditable and does not.

Redacted everywhere a value can escape:

- **Logging.** Request logging is `DEBUG` on the `eventium` logger. Headers go
  through `redact_headers`, bodies through `redact_body`.
- **`repr()`.** Of the client, of `ClientOptions`, and of `CreatedApiKey` —
  the one response that carries a secret, so that printing the result of a
  create call does not write a live credential into a log.
- **Exception text.** An `APIStatusError` carries the response headers; the
  request credential is not among them, and a test asserts the key appears
  nowhere in the exception or its headers.

A masked value keeps a four-character prefix and the length
(`evk_...[redacted, len=24]`), so two different keys stay distinguishable in a
log and "my key is 0 characters long" — by far the most common cause of a 401 —
is diagnosable without exposing anything usable.

## Redirects

Not followed by default. A `3xx` raises `UnexpectedRedirectError` naming the
`Location` the gateway wanted, rather than being returned as an empty body
that fails later as an unrelated parse error.

With `follow_redirects=True`, **a cross-origin redirect is still never
followed**, and the refusal is logged at `WARNING`. The destination of a
redirect is chosen by the response, not by the caller; following one with the
credential attached is how an API key ends up in a third party's access log.
Scheme, host and port must all match. Hops are capped at five regardless.

## Retries

A **non-idempotent** request is retried only when the server said
`retryable: true` in its own error envelope, or when the caller supplied an
`idempotency_key`. A `503` on a bare `POST` is not replayed: it may already
have been applied, and a silent duplicate write is worse than an error the
caller can see.

Backoff is exponential with **full jitter** (`uniform(0, ceiling)`), capped.
A server `Retry-After` is honoured when it is within 30 seconds and ignored
beyond that — blocking a caller's thread for ten minutes is not politeness.
The HTTP-date form of `Retry-After` is deliberately not honoured, because
acting on an absolute timestamp means trusting the client clock.

## Bounded resource consumption

- Per-phase timeouts, always set: connect 10s, read 60s, write 30s, pool 10s.
- Retries bounded by `max_retries` (default 2) with a bounded backoff ceiling.
- Redirect hops capped at 5.
- `collect()` pagination capped at 100 pages, and stops on a repeated cursor.
- Body redaction depth capped at 6, so a self-referential structure cannot
  turn a log call into a hang.
- Streams are closed by their context manager, including on early exit.

## Tenant isolation and authorization

The SDK **enforces nothing** about authorization, and must not be read as if
it did. Every authorization decision is the server's. What the SDK does is
avoid getting in the way of one:

- It never caches an authorization answer, so a revoked key stops working on
  the next call rather than at the end of a TTL.
- `me.capabilities()` returning `503` is surfaced as `503`, not as an empty
  capability set. The entitlement authority **fails closed**, and "unknown" is
  not "denied" — a client that defaulted to an empty set would show a user the
  wrong answer during a dependency outage.
- `403` is surfaced with `code` and `capability` intact, so scope, membership
  and plan can be told apart. Branching on the prose message instead is how an
  integration breaks on a wording change.
- No published operation lets this SDK address another tenant's data, and the
  SDK calls no unpublished operation. `tests/test_contract_coverage.py` asserts
  no path under `/api/internal/`, `/internal/`, `/api/admin/` or
  `/api/apex/admin/` is reachable through it.

## Atlas memory

Atlas is the authoritative representation, and memory is reached only through
Atlas's supported authorized interfaces. This SDK reaches none of them
directly, because the published contract exposes none of them directly.
Memory is written and read through the product path —
`documents.ingest()`, `chat.stream()` and its `atlas.*` events, and
`workspaces.select_memory()`.

That is an architectural boundary, not a gap to route around. A client that
addressed a memory bank directly would bypass tenant isolation and governed
execution.

## Webhook destinations

Registering a plaintext `http://` destination outside localhost is refused.
Deliveries carry tenant data and a signature; posting them unencrypted over
the public internet discloses both, and the server cannot tell whether the
caller meant to.

**Signature verification is not implemented**, and that is a security decision
rather than an omission. The contract publishes no signing header, algorithm,
canonicalisation or secret-distribution mechanism. A verifier written against
a guess would either reject valid deliveries or — far worse — accept forged
ones while appearing to verify them. Tracked as contract dependency **CD-6**.

## What this SDK does not protect you from

Stated plainly, because a security document that only lists strengths is
misleading:

- **A leaked key.** Redaction covers this library's own output. If you print
  `client.options.api_key`, log your own environment, or commit a `.env`, that
  is outside its reach. Rotate keys in the
  [API keys console](https://api.eventium.ai/keys) or with
  `client.api_keys.delete()`.
- **An over-scoped key.** The SDK sends the key you give it. Request the
  narrowest scopes your integration needs.
- **A browser.** Do not ship a developer API key in client-side JavaScript or
  any public bundle. A key in a browser is a public key. Browser applications
  must call your own server, which holds the credential.
- **TLS trust decisions.** Certificate verification is `httpx`'s, with its
  defaults, which verify. The SDK exposes no option to disable it.

## Reporting a vulnerability

Report security issues in this package through
<https://www.eventium.ai/contact>, which reaches Titan Virtual Corp., the
legal owner of this package. Do not open a public issue with reproduction
details for an unpatched flaw.

Please include the SDK version (`eventium.__version__`), the contract version
(`eventium.contract_version()`) and, if the report concerns a live call, the
`request_id` from the error — that is the field Eventium needs to find the
request in its own logs.
