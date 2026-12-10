# Maintaining the Eventium SDKs

How this package stays correct as the API moves, and how the same machinery
serves the other language SDKs. Written for whoever owns the SDKs next.

## 1. One authoritative contract

```
sdk/contract/
  openapi.json          the authoritative snapshot, formatted canonically
  contract.lock.json    version, digests, source URL, gateway commit, pinned_at
  pipeline/
    contract_lib.py     the only code that reads a contract document
    pin_contract.py     fetch, pin, sync the per-language copies, or --check
    check_drift.py      live vs pinned, classified and exit-coded
```

Each language SDK **vendors** a byte-identical copy inside its own package
(`sdk/python/src/eventium/contract/openapi.json`), so a client can state which
contract it implements without a network call. `pin_contract.py --check`
asserts the copies have not diverged, and `tests/test_shared_pipeline.py`
asserts it again from the Python side.

The digest in the lock file is computed over **canonical JSON** (sorted keys,
no whitespace), so the server reformatting its output does not read as a
contract change. A second digest over the exact file bytes is kept for
provenance.

## 2. Detecting drift

```bash
python sdk/contract/pipeline/check_drift.py          # any language
python sdk/python/scripts/check_contract_drift.py    # from the Python package
```

Exit codes, and they are the interface:

| Code | Meaning | What it calls for |
|---|---|---|
| `0` | No drift | nothing |
| `1` | **Additive** — new operations, new optional parameters, relaxed requirements, new documented statuses | a minor release when the new surface is wanted |
| `2` | **Breaking** — removed operation, newly required parameter or body field, changed security, an operation leaving the developer contract | a release decision, and probably a major version |
| `3` | The live contract could not be fetched | investigate; **not** "the contract is fine" |

`3` is separate from `0` on purpose. A drift check that reports success when
it could not reach the API is worse than no check.

Run it in CI daily, not only on a release. Contract drift originates in the
gateway, so it will not appear in any SDK pull request.

## 3. Picking up a contract change

```bash
python sdk/contract/pipeline/pin_contract.py --sync-vendored
cd sdk/python && pytest -m "not live"
```

The suite will fail where the change actually matters, which is the design:

- `test_contract_coverage.py` fails if a published operation is neither
  wrapped nor listed in `EXCLUDED` with a reason, and if an exclusion names
  an operation that no longer exists.
- `test_shared_pipeline.py` fails if the vendored copy diverged or the lock
  file stopped describing the snapshot.
- `test_pagination.py` fails the moment a cursor-shaped field appears in the
  contract, which is the signal that the pagination story needs revisiting.

Then: implement or exclude the operation, update
[`API-SUPPORT-MATRIX.md`](API-SUPPORT-MATRIX.md), and add a `CHANGELOG.md`
entry naming **both** the package version and the contract version.

## 4. Versioning

Semantic versioning on the **package**, with the contract version recorded
alongside it:

- **Patch** — a fix with no surface change.
- **Minor** — new operations, new optional arguments, new models. Additive
  contract drift lands here.
- **Major** — a removed or renamed method, a changed default, a changed
  exception type. Breaking contract drift usually lands here.

A contract change does not force a package major by itself. What matters is
whether **callers of this library** break. A removed operation does; a
removed operation this SDK never wrapped does not.

The version lives in exactly one place, `src/eventium/_version.py`, which
`pyproject.toml` reads. A wheel whose metadata and `__version__` disagree is
not possible.

## 5. Deprecation

When an operation is withdrawn from the contract:

1. In the next **minor** release, keep the method, emit a
   `DeprecationWarning` naming the replacement, and record it in the
   changelog and the support matrix.
2. Keep it for at least **two minor releases** or 90 days, whichever is
   longer.
3. Remove it in the next **major**.

Never silently change what a method calls. A method that quietly starts
hitting a different operation is indistinguishable from a bug for anyone
reading the caller.

## 6. Release checklist

```bash
cd sdk/python
python ../contract/pipeline/check_drift.py     # expect 0
pytest -m "not live"                           # expect all green
pytest -m live                                 # public checks; authorised ones skip
mypy src/eventium
ruff check .
python -m build                                # wheel + sdist
twine check dist/*
```

Then install the built wheel in a **clean** virtual environment and import it,
because a `pip install -e .` has never proved that a wheel's contents are
complete:

```bash
python -m venv /tmp/verify && /tmp/verify/bin/pip install dist/eventium-*.whl
/tmp/verify/bin/python -c "import eventium; print(eventium.__version__, eventium.contract_version())"
```

Publish only through the authorised registry identity. See
`RELEASE-READINESS.md` for what is prepared and what is still an owner
decision.

## 7. Adding another language

The contract and its validation are shared; the **surface is not**. A
mechanically generated HTTP wrapper is a library nobody enjoys using in any
language, so each SDK is written to be idiomatic in its own ecosystem and
reuses:

- `sdk/contract/openapi.json` — the authoritative operation inventory;
- `contract_lib.inventory()` — a machine-readable form any language's test can
  consume;
- `contract_lib.diff()` — the same drift classification, so two SDKs cannot
  disagree about whether the contract moved;
- the support matrix's statuses, so "unavailable" means the same thing
  everywhere.

What each language must reproduce in its own idiom, because these are the
behaviours users depend on rather than implementation details:

1. Credential in a header, one at a time, never in a URL, refused over
   plaintext.
2. All three error dialects normalised to one error type carrying `code`,
   `retryable` and whether the server stated it.
3. Retries bounded, jittered, and refused for non-idempotent methods absent an
   explicit server statement or an idempotency key.
4. NDJSON streaming with `Last-Event-ID` resumption, cancellation, and a
   truncated-stream error — a 200 is not a completed turn.
5. Secret redaction by name allow-list in logs and string conversions.
6. No unpublished operation in the public surface, asserted by a test against
   the shared contract.
7. Published examples executed by the test suite, not merely displayed.

See [`../../MULTI-LANGUAGE-PROGRAM.md`](../../MULTI-LANGUAGE-PROGRAM.md) for
the language roadmap and per-language status.

## 8. CI

`.github/workflows/sdk-python.yml` runs the offline suite, `mypy`, `ruff`, the
build and `twine check` on every push, across the supported Python versions,
plus a scheduled drift check that opens work when the contract moves. The
drift job is scheduled rather than push-triggered because, again, drift does
not arrive in a pull request.
