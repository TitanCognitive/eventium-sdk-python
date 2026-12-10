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
    assert CONTRACT["info"]["version"] == "2026-12-10.1"
    assert CONTRACT["servers"][0]["url"] == "https://api.eventium.ai"
    assert len(CONTRACT_PATHS) == 37
    assert len(published_operations()) == 42


def test_the_contract_declares_the_credential_this_sdk_sends():
    schemes = CONTRACT["components"]["securitySchemes"]
    assert schemes["ApiKeyAuth"] == {"type": "apiKey", "in": "header", "name": "X-Api-Key"}

    # BearerAuth MUST BE ABSENT, and this assertion replaced one that
    # required it to be PRESENT.
    #
    # The old line asserted schemes["BearerAuth"]["scheme"] == "bearer" --
    # in a test named for "the credential this SDK sends", which is
    # X-Api-Key. It was never about that. What it actually did was pin
    # this package to a published contract that ADVERTISES Bearer, and
    # production refuses Bearer by class: a garbage token there returns
    # "Bearer compatibility has expired. Exchange it through
    # /api/auth/session." So the snapshot this test was guarding offered
    # external developers a dead credential, on the artifact onboarding
    # reads first. Advertised-but-inert, enforced by a test.
    #
    # THE OMISSION IS CONDITIONAL, SO READ A FAILURE HERE CAREFULLY.
    # /api/openapi.json drops BearerAuth only while
    # compatibility_active() is false, and declares that it did so in
    # x-eventium-omitted-security-schemes. The scheme is deliberately
    # still present in the SOURCE gateway document, because its presence
    # there is what makes the conditional omission observable -- deleting
    # it upstream would make the omission permanent and silent and void
    # that control.
    #
    # So if this fails because BearerAuth came back, the server re-enabled
    # Bearer compatibility. The correct response is a deliberate
    # re-vendor decision about whether this SDK should offer it, NOT
    # editing this assertion to match.
    assert "BearerAuth" not in schemes, (
        "the pinned contract advertises BearerAuth, which production refuses "
        "by class; re-pin, or decide deliberately that Bearer is offered again"
    )


def test_every_path_in_PATHS_has_a_METHOD_THAT_CALLS_IT():
    """Being in ``PATHS`` is not being wrapped, and the wrap gate could not tell.

    ``test_every_published_operation_is_wrapped_or_deliberately_excluded``
    compares published operations against ``PATHS.values()``. So adding a key
    to ``PATHS`` satisfies it with **no caller anywhere** -- which is exactly
    what happened on 2026-12-02: ``developer_mcp_test_catalog`` was added to
    ``PATHS`` while its method was left behind on a different resource class,
    the whole suite went green at 11/11, and the support matrix was edited to
    name ``dev_agent.mcp_test_catalog()``, a method that did not exist. A
    published doc claimed a wrapper the package could not provide.

    The gate measured a DICTIONARY, and "wrapped" is a claim about CODE. This
    asserts the thing the other test is named for: every path the SDK says it
    calls is referenced by at least one resource method.
    """

    sources = "".join(
        p.read_text(encoding="utf-8")
        for p in sorted((Path(__file__).parent.parent / "src" / "eventium" / "resources").glob("_*.py"))
        if p.name != "_shared.py"
    )
    # A PATHS entry MAY legitimately have no caller when the operation is
    # deliberately excluded -- auth_session is the live case: it is in PATHS
    # because the package names the browser session route, and EXCLUDED
    # because me.scopes() answers for a key instead. Finding that on this
    # assertion's first run is what shows it discriminates rather than
    # decorates.
    excluded_paths = {path for _method, path in EXCLUDED}
    for name, path in PATHS.items():
        if path in excluded_paths:
            continue
        assert 'PATHS["%s"]' % name in sources, (
            "PATHS[%r] -> %r is declared, is NOT excluded, and no resource "
            "method calls it; it is listed, not wrapped" % (name, path)
        )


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
