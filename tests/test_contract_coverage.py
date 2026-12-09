"""The SDK's surface against the published contract, in both directions.

These are the tests that make the support matrix enforceable rather than
aspirational:

* every path the SDK calls must be in the published contract -- so an
  invented or mistyped operation cannot ship;
* every published operation must be either wrapped or listed as deliberately
  excluded -- so an operation cannot be quietly dropped and later described
  as "not supported".
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, Set, Tuple

import eventium
from eventium.resources._shared import PATHS

CONTRACT = eventium.contract_snapshot()
CONTRACT_PATHS: Set[str] = set(CONTRACT["paths"])
HTTP_METHODS = ("get", "post", "put", "patch", "delete")

#: Published operations this release deliberately does not wrap, each with the
#: reason recorded in docs/API-SUPPORT-MATRIX.md section 3. Adding an entry
#: here is a decision; it is not a way to silence this test.
EXCLUDED: Dict[Tuple[str, str], str] = {
    ("GET", "/api/auth/session"): "browser session flow; me.scopes() answers for a key",
    ("POST", "/api/auth/password/sign-in"): "browser session flow, sets an HttpOnly cookie",
    ("POST", "/api/auth/password/sign-up"): "browser session flow",
    ("POST", "/api/auth/password/reset"): "browser session flow",
    ("POST", "/api/auth/password/recovery/confirm"): "browser session flow",
    ("GET", "/api/auth/password/recovery/callback"): "browser redirect callback",
    ("GET", "/api/auth/oauth/google/start"): "browser redirect flow",
    ("GET", "/api/auth/oauth/callback"): "browser redirect callback",
    ("POST", "/api/auth/logout"): "browser session flow",
}


def published_operations() -> Set[Tuple[str, str]]:
    operations: Set[Tuple[str, str]] = set()
    for path, item in CONTRACT["paths"].items():
        for method in item:
            if method.lower() in HTTP_METHODS:
                operations.add((method.upper(), path))
    return operations


def test_the_pinned_contract_is_the_document_we_think_it_is():
    assert CONTRACT["info"]["title"] == "Eventium API"
    assert CONTRACT["info"]["version"] == "2026-08-11"
    assert CONTRACT["servers"][0]["url"] == "https://api.eventium.ai"
    # 34/39 until the pin was refreshed on 2026-11-29. The live contract had
    # gained three developer-tier operations on 2026-11-20 -- /api/dev/agent/
    # models, /api/dev/agent/turn, /api/developer/mcp-test/catalog -- and
    # `info.version` did NOT move, because it is a hardcoded literal in the
    # gateway. So a currency check keyed on the version cannot detect this
    # happening again; the only thing that caught it was test_live comparing
    # path SETS, and it had been red for eight days.
    assert len(CONTRACT_PATHS) == 37
    assert len(published_operations()) == 42


def test_the_contract_declares_the_credential_this_sdk_sends():
    schemes = CONTRACT["components"]["securitySchemes"]
    assert schemes["ApiKeyAuth"] == {"type": "apiKey", "in": "header", "name": "X-Api-Key"}
    # BearerAuth is GONE, and its absence is the assertion.
    #
    # The pin refresh moved securitySchemes from ["ApiKeyAuth", "BearerAuth"]
    # to ["ApiKeyAuth"], root `security` from two schemes to one, and
    # BearerAuth-declaring operations from 1 to 0. Measured in production with
    # invalid credentials only:
    #
    #   Bearer only  ->  401 "Bearer compatibility has expired.
    #                         Exchange it through /api/auth/session."
    #
    # So the contract is right and the SDK stopped offering the credential
    # (see `_base.py`). This test's NAME is the invariant worth keeping: the
    # contract must declare the credential this SDK sends, and it now sends
    # exactly one.
    assert "BearerAuth" not in schemes, (
        "BearerAuth reappearing means the gateway un-sunset Bearer "
        "compatibility; _base.py currently refuses that credential outright "
        "and would need revisiting before this assertion is relaxed"
    )
    assert CONTRACT["security"] == [{"ApiKeyAuth": []}]


def test_every_path_the_sdk_calls_is_published():
    for name, path in PATHS.items():
        assert path in CONTRACT_PATHS, (
            f"{name} -> {path!r} is not in the published contract"
        )


def test_every_published_operation_is_wrapped_or_deliberately_excluded():
    wrapped_paths = set(PATHS.values())
    unaccounted = []
    for method, path in sorted(published_operations()):
        if (method, path) in EXCLUDED:
            continue
        if path not in wrapped_paths:
            unaccounted.append(f"{method} {path}")
    assert not unaccounted, (
        f"published operations neither wrapped nor excluded: {unaccounted}. Wrap them, or "
        "add them to EXCLUDED with a reason and record it in "
        "docs/API-SUPPORT-MATRIX.md"
    )


def test_excluded_operations_are_all_real_operations():
    # An exclusion for an operation that does not exist is stale bookkeeping
    # that would hide a genuine gap.
    published = published_operations()
    for operation in EXCLUDED:
        assert operation in published, f"{operation} is excluded but not published"


def test_every_excluded_operation_is_an_auth_flow_operation():
    # The exclusion rationale is "browser session flow". If a developer-tier
    # operation were ever added here, the rationale would no longer hold.
    for method, path in EXCLUDED:
        tier = CONTRACT["paths"][path][method.lower()].get("x-eventium-tier")
        assert tier == "auth_flow", f"{method} {path} is tier {tier}"


def test_the_sdk_calls_no_privileged_or_internal_path():
    # api_surface.py keeps privileged and internal operations out of the
    # published document; this asserts the SDK has not reached around it.
    for path in PATHS.values():
        assert not path.startswith(("/api/internal/", "/internal/", "/api/admin/"))
        assert "/apex/admin" not in path


def test_the_support_matrix_documents_every_path_the_sdk_calls():
    matrix = (Path(__file__).parent.parent / "docs" / "API-SUPPORT-MATRIX.md").read_text(
        encoding="utf-8"
    )
    for name, path in PATHS.items():
        # The matrix writes templated paths with shortened placeholders in a
        # couple of rows, so compare on the stable prefix.
        prefix = re.split(r"\{", path)[0].rstrip("/")
        assert prefix in matrix, f"{name} ({path}) is absent from the support matrix"


def test_the_support_matrix_states_the_contract_version_it_was_measured_against():
    matrix = (Path(__file__).parent.parent / "docs" / "API-SUPPORT-MATRIX.md").read_text(
        encoding="utf-8"
    )
    assert eventium.contract_version() in matrix


def test_the_changelog_states_the_contract_version():
    changelog = (Path(__file__).parent.parent / "CHANGELOG.md").read_text(encoding="utf-8")
    assert eventium.contract_version() in changelog
    assert eventium.__version__ in changelog


def test_no_projects_operation_is_claimed_anywhere():
    # The published contract has no /projects collection. If the SDK ever
    # grows client.projects without the contract growing the operation, this
    # fails -- which is the point.
    assert not any("project" in path for path in CONTRACT_PATHS)
    assert not any("/projects" in path for path in PATHS.values())
    with eventium.Eventium(api_key="evk_x") as client:
        assert not hasattr(client, "projects")
