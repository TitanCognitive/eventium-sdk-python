# eventium 0.1.0 — release readiness

Status as of **2026-11-12**. The distinction this document exists to keep
clear: **engineering complete** is not **public release complete**, and
collapsing the two is how a package gets announced before anyone can install
it.

> **2026-11-12 — SDK-DEFECT-01, fixed in `b368e3d`.** `api_keys.list()`
> returned an empty list from a successful, non-empty response: `GET
> /api/api-keys` returns its collection under `keys`, and `COLLECTION_KEYS`
> did not include it. **No artefact built before `b368e3d` may be
> published.** The table in §1 has been re-measured against the fix.
>
> Read that table as *gates that were run*, not *proof the library is
> correct*. Every one of them was green while this bug shipped, because the
> fixture for this endpoint had been written to match the code rather than
> the contract. Full record:
> `.codex/operator/program/sdk-20261111/evidence/SDK-DEFECT-01-page-collection-keys.md`.

| | Status |
|---|---|
| **Engineering** | ✅ Complete and verified |
| **Public release** | ⛔ Blocked on one owner decision (PyPI identity) |

---

## 1. What is verified

Every line here was executed; nothing is projected. The "measured" column
says when, because a gate re-run after the SDK-DEFECT-01 fix and a gate last
run before it are not the same evidence.

| Gate | Result | Measured |
|---|---|---|
| Offline test suite, Python 3.14 | **357 passed**, 21 live tests deselected | 2026-11-12, post-fix |
| Offline test suite, Python 3.11 | **357 passed**, 21 deselected | 2026-11-12, post-fix |
| Live checks against `api.eventium.ai` | **9 passed**, 9 authorised checks skipped (see §3) | 2026-11-11 |
| `mypy src/eventium` | **Success: no issues found in 13 source files** | 2026-11-12, post-fix |
| `ruff check .` | **All checks passed** | 2026-11-12, post-fix |
| `python -m build` | wheel + sdist built | 2026-11-12, post-fix |
| `twine check dist/*` | **PASSED** on both artefacts | 2026-11-12, post-fix |
| Wheel carries the fix | `COLLECTION_KEYS` in the built wheel includes `keys` | 2026-11-12 |
| Clean-venv install of the wheel, 3.14 | imports, 34 contract paths present, 12 namespaces, live `/api/health` 200, live 401 typed correctly | 2026-11-11 |
| Clean-venv install of the wheel, 3.11 | imports, live `/api/health` 200 | 2026-11-11 |
| `py.typed` and `contract/openapi.json` in the wheel | present — 19 files, `openapi.json` 70,810 bytes | 2026-11-12, post-fix |
| Contract drift vs live gateway | **exit 0, no drift** | 2026-11-11 |
| Vendored contract copy vs authoritative snapshot | **identical** | 2026-11-11 |

Artefacts, rebuilt 2026-11-12 from `b368e3d`:
`dist/eventium-0.1.0-py3-none-any.whl` (58,366 bytes),
`dist/eventium-0.1.0.tar.gz` (107,383 bytes). The wheel is smaller than the
2026-11-11 one (61,758) despite carrying more code; its 19 members were
listed to confirm nothing is missing, and the difference is the build
backend's compression, not content.

Both ends of the supported range were re-run against the fix and agree
exactly (357/21). This host has only 3.14, so **3.11.18 was measured in a
`python:3.11-slim` container** against a copy of the tree — the same code,
a different interpreter. 3.9, 3.10, 3.12 and 3.13 remain covered by the CI
matrix in `.gitea/workflows/sdk-python.yml` and by
`tests/test_python_compatibility.py`, as described below.

### Python versions

Executed here: **3.11.9** and **3.14.5** — the ends of the supported range.
3.9, 3.10, 3.12 and 3.13 are declared, covered by the CI matrix in
`.gitea/workflows/sdk-python.yml`, and guarded in the meantime by
`tests/test_python_compatibility.py`, which parses every module with
`ast.parse(..., feature_version=(3, 9))` and refuses an import of anything
newer than the declared floor. That is real evidence of syntax compatibility;
it is not the same as having run the suite on a 3.9 interpreter, and this
document does not claim otherwise.

---

## 2. Owner decisions needed before publication

Three, and only the first is blocking.

### OD-1 — PyPI distribution name and publishing identity  ⛔ **blocking**

`eventium` is **unregistered on PyPI** (checked 2026-11-11:
`GET https://pypi.org/pypi/eventium/json` → 404). So are `eventium-sdk`,
`eventium-client` and `eventium-api`. The preferred name is therefore
available, and the package is configured for it.

What is needed:

1. A PyPI account or organisation that Eventium controls, and a confirmation
   that `eventium` is the name to claim.
2. A **project-scoped API token**, or — better — a **Trusted Publisher**
   configuration for this repository, so no long-lived token exists at all.

No credential for any registry is present in this environment, and the SDK
will not publish without one. This is recorded rather than worked around:
publishing to a registry is externally irreversible, and claiming a name on a
public index is exactly the sort of decision that belongs to the owner.

**Recommendation:** claim `eventium`, publish `0.1.0` to TestPyPI first,
install it from there in a clean environment, then publish to PyPI.

### OD-2 — Licence confirmation  ⚠️ **non-blocking, but confirm before publishing**

Shipped as **Apache-2.0** (`LICENSE`, `Copyright 2026 Eventium`). No other
Eventium repository carries a licence file, so there was no house choice to
follow. Apache-2.0 is the convention for an official API client: permissive,
with an explicit patent grant.

Changing it after publication is awkward, so it is worth one line of
confirmation now.

### OD-3 — Support and issue destination  ⚠️ **non-blocking**

`pyproject.toml` points `Issues` at `https://developer.eventium.ai/support/`.
If SDK issues should go somewhere else — a public tracker, a specific
address — it should be set before the first release, because the metadata is
immutable per version on PyPI.

---

## 3. What is *not* verified, and why

Stated plainly. An authorised round trip against production did **not**
happen, and no test pretends otherwise.

### PD-1 — a customer API key cannot call the public API at all

`public.atlas_plan_limits` holds **0 rows**. `_get_plan_limits` returns
`(None, None)`, and `_enforce_paid_key_limits` then fails closed with
`503 "Plan limits not configured"` — before any handler runs, for **every**
non-sandbox key. Setting per-plan limits is an owner-side commercial
decision, not a repair.

### PD-3 — sandbox key issuance is no longer anonymous

`POST /api/dev/sandbox-key` answered `403` on 2026-11-11:
*"Sandbox key issuance is not authorized for anonymous callers"*. That is the
intended result of a security fix the DevX workstream landed the same day.
Minting a key now needs a signed-in identity or `X-Sandbox-Secret`, and the QA
identities were expired.

### Consequence

The nine authorised live checks in `tests/test_live.py` are written, real, and
**skip** rather than fake a result. When a usable credential exists:

```bash
EVENTIUM_API_KEY=evk_... pytest -m live
```

Full detail, with the probe responses, in
`docs/evidence/live-verification-20261111.json`.

---

## 4. Publishing procedure, once OD-1 is settled

```bash
cd sdk/python

# 1. Confirm the contract has not moved since the tests ran.
python ../contract/pipeline/check_drift.py          # expect exit 0

# 2. Re-run everything.
pytest -m "not live" -q && mypy src/eventium && ruff check .

# 3. Build fresh artefacts.
rm -rf dist && python -m build && twine check dist/*

# 4. TestPyPI first, and install from it in a clean environment.
twine upload --repository testpypi dist/*
python -m venv /tmp/t && /tmp/t/bin/pip install -i https://test.pypi.org/simple/ \
  --extra-index-url https://pypi.org/simple/ eventium
/tmp/t/bin/python -c "import eventium; print(eventium.__version__)"

# 5. PyPI.
twine upload dist/*

# 6. Verify the real thing from a clean environment.
python -m venv /tmp/p && /tmp/p/bin/pip install eventium
/tmp/p/bin/python -c "import eventium; print(eventium.__version__, eventium.contract_version())"
```

Prefer **Trusted Publishing** over a token: it removes the long-lived
credential entirely and gives PyPI-side provenance attestation, which is the
nearest thing to supply-chain assurance available on that index today.

---

## 5. Documentation release — sequenced after publication, deliberately

`https://developer.eventium.ai/sdks/` currently says:

> No packaged SDK yet. The contract is the SDK.

and, further down:

> If a client library ships later, it will be listed here with its real
> package name and a version you can install.

**That page stays exactly as it is until `pip install eventium` works.** It is
accurate today, and it was made accurate on 2026-11-10 by withdrawing a
`titanvx_sdk` example that named a package existing in no repository and on no
index. Replacing a true statement with a premature one would undo that repair.

The replacement page is written and waiting at
`sdk/docs-site/sdks-index.html`, with the language selector the multi-language
programme calls for and Python marked **Available** only in the copy that
ships after publication. Integration is the DevX session's to land, since it
owns the three developer sites and their shared chrome; the handoff note is
`sdk/docs-site/HANDOFF-TO-DEVX.md`.

---

## 6. Summary

Engineering is finished and the evidence is on disk. One owner decision —
the PyPI identity — stands between `0.1.0` and
`pip install eventium`. Everything downstream of that (the docs page, the
`Available` badge, the announcement) is sequenced behind it on purpose, so no
Eventium surface claims an installable package before one exists.
