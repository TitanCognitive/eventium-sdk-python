# Eventium Python SDK — API support matrix

**Measured 2026-11-11** against the live published contract
`https://api.eventium.ai/api/openapi.json` (`info.version` **2026-08-11**,
34 paths / 39 operations, sha256
`f4cef80a67595687de1630766394cfa4f6c79d3467a40513722b20dc64d380fb`), the
the deployed gateway at the time of measurement, and the source of
`backend/unified_chat/api_surface.py` at that commit.

> **Superseded contract — read before relying on any status below.** The
> measurement above is accurate for **2026-11-11**. Since then the live contract
> has advanced to **`2026-12-10.1`** (37 paths / 42 operations; see
> `../../contract/contract.lock.json`). The statuses in this document have
> **not** been re-measured against the current contract, so treat them as a
> dated snapshot: any "not published" / "unsupported" claim in particular must
> be re-checked against `2026-12-10.1` before it is relied on.

This document exists so that "the SDK cannot do X" is always answerable with a
reason. Four statuses are used, and they are not interchangeable:

| Status | Meaning |
|---|---|
| **Supported** | Published in the contract and wrapped by this SDK. |
| **Partial** | Published, wrapped, but the contract leaves part of the shape undescribed, so the SDK forwards rather than models it. |
| **Unavailable** | The capability exists in the platform but has no published operation. Not wrapped. Recorded as a contract dependency. |
| **Excluded** | Published, but deliberately not wrapped, with a stated reason. |

---

## 1. Operation coverage

All 39 published operations are accounted for. 36 are wrapped; 3 are excluded
with reasons in §3.

| Operation | Tier | SDK method | Status |
|---|---|---|---|
| `GET /api/health` | public | `health.check()` | Supported |
| `GET /api/health/deps` | public | `health.dependencies()` | Partial — open object, returned as `.raw` |
| `GET /api/public-config` | public | `platform.config()` | Supported |
| `GET /api/me/scopes` | developer | `me.scopes()` | Supported |
| `GET /api/me/capabilities` | developer | `me.capabilities()` | Supported |
| `GET /api/api-keys` | developer | `api_keys.list()` | Supported |
| `POST /api/api-keys` | developer | `api_keys.create()` | Supported |
| `DELETE /api/api-keys/{key_id}` | developer | `api_keys.delete()` | Supported |
| `GET /api/webhooks/events` | developer | `webhooks.event_types()` | Supported |
| `GET /api/webhooks/endpoints` | developer | `webhooks.endpoints.list()` | Supported |
| `POST /api/webhooks/endpoints` | developer | `webhooks.endpoints.create()` | Supported |
| `PATCH /api/webhooks/endpoints/{id}` | developer | `webhooks.endpoints.update()` | Supported |
| `DELETE /api/webhooks/endpoints/{id}` | developer | `webhooks.endpoints.delete()` | Supported |
| `GET /api/webhooks/deliveries` | developer | `webhooks.deliveries()` | Supported |
| `POST /api/webhooks/test` | developer | `webhooks.send_test()` | Supported |
| `GET /api/chat/threads` | developer | `chat.threads.list()` | Supported |
| `POST /api/chat/threads` | developer | `chat.threads.create()` | Supported |
| `POST /api/chat/stream` | developer | `chat.stream()` | Supported (NDJSON) |
| `GET /api/mcp/tools` | developer | `mcp.tools.list()` | Supported |
| `POST /api/mcp/tools/install` | developer | `mcp.tools.install()` | Partial — no response schema published |
| `POST /api/mcp/tools/invoke` | developer | `mcp.tools.invoke()` | Partial — open result object |
| `GET /api/skills` | developer | `skills.list()` | Partial — open object |
| `POST /api/skills/install` | developer | `skills.install()` | Partial — no response schema published |
| `GET /api/marketplace/listings` | developer | `marketplace.list_listings()` | Supported |
| `POST /api/marketplace/listings` | developer | `marketplace.create_listing()` | Partial — no request schema published |
| `POST /api/marketplace/listings/{id}/install` | developer | `marketplace.install()` | Supported |
| `POST /api/documents/ingest` | developer | `documents.ingest()` | Supported |
| `POST /api/media/uploads/init` | developer | `media.init_upload()` | Partial — response is an unnamed DTO |
| `GET /api/dev/agent/models` | developer | `dev_agent.models()` | Supported — forwarded unchanged; the published 200 declares no schema properties |
| `POST /api/dev/agent/turn` | developer | `dev_agent.turn()` | Supported — returns `AgentStream` (`text/event-stream`), **not** `ChatStream` (`application/x-ndjson`); the two framings cannot share a reader. **No resume:** this route does not accept `Last-Event-ID`, so an interrupted turn is re-run |
| `GET /api/developer/mcp-test/catalog` | developer | `developer.mcp_test_catalog()` | Supported — the MCP testing allowlist **and this credential's scopes**; the one published route answering "what is my key allowed to do" |
| `POST /api/workspaces/{id}/agent-selection` | developer | `workspaces.select_agent()` | Partial — no request schema published |
| `POST /api/workspaces/{id}/memory-selection` | developer | `workspaces.select_memory()` | Partial — no request schema published |
| `GET /api/auth/session` | auth_flow | — | Excluded (§3) |
| `POST /api/auth/password/sign-in` | auth_flow | — | Excluded (§3) |
| `POST /api/auth/password/sign-up` | auth_flow | — | Excluded (§3) |
| `POST /api/auth/password/reset` | auth_flow | — | Excluded (§3) |
| `POST /api/auth/password/recovery/confirm` | auth_flow | — | Excluded (§3) |
| `GET /api/auth/password/recovery/callback` | auth_flow | — | Excluded (§3) |
| `GET /api/auth/oauth/google/start` | auth_flow | — | Excluded (§3) |
| `GET /api/auth/oauth/callback` | auth_flow | — | Excluded (§3) |
| `POST /api/auth/logout` | auth_flow | — | Excluded (§3) |

"Partial" above always means the same thing: the operation works and the SDK
calls it, but the contract does not publish a schema for part of its request
or response, so the SDK forwards the caller's mapping and returns the decoded
body rather than inventing field names. Each one is a documentation gap worth
closing in the contract, listed in §5.

---

## 2. Product family coverage

The mandate asks specifically about ten families. Each is answered from the
contract, not from the product's existence.

### 2.1 Account and project discovery — **Partial**

`me.scopes()` and `me.capabilities()` are published and wrapped.

**There is no published `/projects` operation.** Probed live 2026-11-11:
`GET /api/projects` and `GET /v1/projects` both answer `401`, and an
unregistered path answers `405` on this gateway, so both routes are
*registered* — they exist and require authentication — but neither appears in
`openapi.json`. `api_surface.py` classifies `/v1/*` as the developer-facing
agent surface mapped to `apex_workspace`, which is why it is not in the
administrative deny table, yet the published document contains no `/v1` path
at all.

Consequence for the interface in the mandate: `client.projects.list()` is
**not implemented**, because implementing it would mean calling an operation
with no published compatibility guarantee. Use `me.scopes()` and filter on
`kind`. Contract dependency **CD-1** in §5.

### 2.2 Agent management and supported execution — **Unavailable**

No published operation creates, lists, updates or executes an agent.
`workspaces.select_agent()` chooses which agent a workspace uses, and the
request schema for it is not published. Agent execution reaches the platform
through `chat.stream()`. Contract dependency **CD-2**.

### 2.3 Atlas and memory operations — **Partial, by design**

Atlas is the authoritative representation, and memory is reached only through
Atlas's supported authorized interfaces. None of them is addressable directly
from the published contract, and this SDK does not attempt to reach them: memory is written and read through the
product path — `documents.ingest()` for intake, `chat.stream()` for grounded
recall (`atlas.evidence` / `atlas.no_evidence` / `atlas.write.acknowledged`
events), and `workspaces.select_memory()` to choose which memory a workspace
uses.

This is a deliberate architectural boundary, not a missing feature. Bypassing
it would bypass tenant isolation and governed execution. No published
operation deletes a memory; that limitation is the platform's, recorded
against the certification programme as `DEF-ATLAS-USER-MEMORY-DELETE`.

### 2.4 Nova and Orion — **Unavailable as named surfaces**

Neither has a dedicated published operation. Nova (personal workspace) and
Orion (team workspace) are reached through the same chat and workspace
operations, differentiated by the scope you pass. Channel messaging,
membership and threading — Orion's distinguishing features — have no published
operations. Contract dependency **CD-3**.

### 2.5 Forge — **Unavailable**

No published operation. Contract dependency **CD-3**.

### 2.6 Apex execution — **Unavailable in the published contract**

Apex is the governed engineering and execution surface. `api_surface.py` maps
`/v1/*` to the `apex_workspace` capability and describes it as "the
developer-facing agent surface — chat, projects, sessions, artifacts", and two
`/v1/diagnostics/*` operations are explicitly described there as ones "an SDK
may legitimately call with a key". **None of `/v1/*` is in the published
OpenAPI document**, so none of it is wrapped here. This is the single largest
gap between what the platform treats as developer-facing and what it
publishes, and it is the most valuable contract dependency to close:
**CD-1**/**CD-4**.

### 2.7 Pilot — **Unavailable**

No published operation. Contract dependency **CD-3**.

### 2.8 Aurora — **Unavailable**

No published operation. Aurora is live at `aurora.eventium.ai` with its own
surface. Contract dependency **CD-3**.

### 2.9 Exchange discovery and commercial APIs — **Partial**

`marketplace.list_listings()`, `marketplace.create_listing()` and
`marketplace.install()` are published and wrapped. The install operation
answers `403 SUBSCRIPTION_REQUIRED` while the commercial gate is closed; that
is an entitlement state, not a client defect, and the SDK surfaces it as
`PermissionDeniedError` with the code intact.

`GET /api/commercial/atlas-api/usage` is **documented on
`developer.eventium.ai/sdks/` as a worked `X-Api-Key` example and is not in
the published contract** — probed live 2026-11-11, it answers `401`, so it is
registered. A documented operation missing from the contract document is a
contract-coverage defect: **CD-5**.

### 2.10 Webhook management and event subscriptions — **Supported**

The most complete family in the contract: catalogue, endpoint CRUD,
deliveries and a test emitter. All seven operations are wrapped.

Signature verification is **not** implemented in this release. The contract
publishes no signing algorithm, header name or secret-distribution mechanism,
and a verifier written against a guess is worse than none — it would either
reject valid deliveries or accept forged ones. Contract dependency **CD-6**.

---

## 3. Excluded operations, with reasons

The nine `auth_flow` operations are published but not wrapped.

They are **browser session flows**. Sign-in sets an `HttpOnly`, `__Host-`
prefixed cookie scoped to `api.eventium.ai`, and state-changing calls then
require an `X-CSRF-Token` paired with an allow-listed `Origin`. A
server-to-server Python process has no browser, no cookie jar the gateway
would honour across hosts, and no CSRF origin — so wrapping
`password/sign-in` would produce a method that either does not work or
encourages a server to collect and forward end-user passwords. Neither
belongs in an API-key SDK.

`GET /api/auth/session` is excluded for a narrower reason: it answers for a
*session*, and this client authenticates with an API key or a bearer token.
`me.scopes()` is the operation that answers "who is this credential and what
can it reach", and `verify_credential()` uses it.

A caller that genuinely holds a user bearer token can still reach any of these
with `client.request("GET", "/api/auth/session")`, which is public API. The
escape hatch exists; the typed convenience method deliberately does not.

---

## 4. Live verification performed for this release

Recorded in the verification run that produced this matrix.

**Verified against the production gateway, 2026-11-11:**

- `GET /api/health` → 200, and the pinned contract was fetched from
  `GET /api/openapi.json` → 200.
- `GET /api/public-config` → 200 with `mcp_url` present.
- Authentication failure paths, which is where an SDK's error handling is
  actually exercised: an absent credential and an invalid `evk_` key both
  → 401, in the **flat** `{"error": "..."}` dialect rather than the canonical
  envelope. That observation is the reason `error_from_response` parses three
  dialects, and it was found by probing rather than by reading the contract,
  which documents only the envelope.
- An unregistered path → 405 with Werkzeug's own body shape — the third
  dialect.

**Not verified against production, and why:**

An authorised round trip with a real API key was not performed. Two
independent gates prevent it, and neither is something a client can route
around:

1. **Non-sandbox API keys fail closed before any handler.**
   `public.atlas_plan_limits` holds 0 rows, so `_get_plan_limits` returns
   `(None, None)` and `_enforce_paid_key_limits` answers `503 "Plan limits
   not configured"`. Every non-sandbox key is affected. Setting per-plan
   limits is an owner-side commercial decision, not a repair.
2. **Sandbox key issuance is no longer anonymous.**
   `POST /api/dev/sandbox-key` answered `403` on 2026-11-11 —
   *"Sandbox key issuance is not authorized for anonymous callers"* — which is
   the intended result of a security fix landed the same day. Minting one now
   needs a signed-in identity or `X-Sandbox-Secret`, and the QA identities
   were expired at the time of writing.

So the authorised-path tests in this repository run against a mock transport
built from the pinned contract, and they are labelled as such. **No synthetic
success evidence was produced for any operation that was not actually
exercised.** When a usable credential is available, `pytest -m live` runs the
same assertions against the real gateway; the suite is written, the credential
is the dependency.

**Observation worth passing on (not an SDK issue):**
`GET /api/dev/sandbox-status` reports `"anonymous_ready": true` while
`POST /api/dev/sandbox-key` refuses anonymous callers. The status field and
the behaviour disagree. Reported to the DevX workstream, whose S5 item covers
status-accuracy defects.

---

## 5. Contract dependencies

Each of these is a request against the **API contract**, not against this SDK.
Closing one makes the corresponding SDK surface implementable without
changing a line of the gateway's behaviour.

| ID | Request | Unblocks |
|---|---|---|
| **CD-1** | Publish the `/v1/*` developer agent surface (projects, sessions, artifacts, diagnostics) in `openapi.json`. The routes exist and `api_surface.py` already classifies them as developer-facing. | `client.projects`, Apex execution, the `client.projects.list()` interface in the SDK mandate |
| **CD-2** | Publish agent lifecycle operations, or state that agents are managed only through workspace selection. | `client.agents` |
| **CD-3** | Decide, per surface, whether Nova channels, Orion channels, Forge, Apex, Pilot and Aurora are part of the external contract. Today they are product surfaces with no published API. | Family-specific namespaces |
| **CD-4** | Publish request/response schemas for the eight operations marked *Partial* above. | Typed models instead of forwarded mappings |
| **CD-5** | Add `GET /api/commercial/atlas-api/usage` to the contract, or stop documenting it as a developer example on `/sdks/`. One of the two is wrong today. | `client.commercial.usage()` |
| **CD-6** | Publish the webhook signature scheme: header name, algorithm, payload canonicalisation, secret distribution and rotation. | `eventium.webhooks.verify_signature()` |
| **CD-7** | Decide whether `Idempotency-Key` is part of the published contract for state-changing operations. The gateway honours it on its upload path; no published operation documents it. | Safe automatic retry of `POST` |
| **CD-8** | Add cursor pagination to the collection operations, or document that they are unpaged. Only `webhooks/deliveries` has `limit`. | `collect()` paging beyond one page |

## 6. Platform dependencies

Not contract questions — operational or commercial state that gates
verification rather than implementation.

| ID | Dependency | Effect |
|---|---|---|
| **PD-1** | `public.atlas_plan_limits` has no rows, so every non-sandbox API key answers `503` on the public API. Owner-side commercial decision. | No authorised live round trip is possible with a customer key |
| **PD-2** | `public.mcp_user_roles` has no rows, so `mcp.eventium.ai/mcp` rejects every key. Owner-side authority decision. | Hosted MCP is unusable for all identities; see `docs/MCP.md` |
| **PD-3** | Sandbox key issuance now requires an authenticated caller. | A credential for live testing must be minted by a signed-in identity |
