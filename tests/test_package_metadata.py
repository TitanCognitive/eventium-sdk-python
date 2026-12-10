"""Package metadata, and the rule that every published URL must be real.

This file exists because of a mistake worth not repeating. The first cut of
this package shipped three URLs that did not exist —
``/sdks/python/``, ``/sdks/python/changelog/`` and ``/support/`` — and an
author address nobody had verified. PyPI metadata is **immutable per
version**, so a wrong link is published forever, and a package whose "Report
issues" button 404s is the same class of defect as an earlier example
that named a package existing nowhere.

So URLs are checked twice:

* **offline**, against :data:`VERIFIED_URLS` — an allow-list, with the date
  each entry was fetched. A URL that is not on the list fails the build,
  which forces someone to verify it rather than type it;
* **live** (``pytest -m live``), by fetching each one and requiring a 2xx.

The allow-list is the part that matters. A live-only check passes in a
repository nobody runs the live suite in.
"""

from __future__ import annotations

from pathlib import Path

import pytest

# tomllib is stdlib only from 3.11, and this package claims >=3.9.
# Importing it unconditionally made BOTH of these modules fail to
# collect on 3.9 and 3.10 -- including the compatibility test itself,
# so the oldest Pythons this SDK advertises were never actually
# exercised: pytest reported '18 deselected, 2 errors in collection'.
try:
    import tomllib
except ModuleNotFoundError:  # 3.9, 3.10
    import tomli as tomllib

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = PACKAGE_ROOT / "pyproject.toml"

#: Legal owner of the published packages. Eventium is the product name; the
#: entity is Titan Virtual Corp., as published on the contact page below.
LEGAL_OWNER = "Titan Virtual Corp."

#: The contact address published on https://www.eventium.ai/contact.
CONTACT_EMAIL = "info@titanvx.com"

#: Every URL this package may publish, each fetched and 2xx on 2026-11-11.
#: Adding an entry means fetching it first.
VERIFIED_URLS = {
    "https://developer.eventium.ai/sdks/": "200 on 2026-11-11",
    "https://api.eventium.ai/api/openapi.json": "200 on 2026-11-11",
    "https://www.eventium.ai/contact": "200 on 2026-11-11",
}

#: Paths that were published once and do not exist. Kept as a regression
#: guard: re-adding one is the specific mistake this file was written for.
KNOWN_BAD_URLS = {
    "https://developer.eventium.ai/support/",
    "https://developer.eventium.ai/support",
    "https://developer.eventium.ai/sdks/python/",
    "https://developer.eventium.ai/sdks/python/changelog/",
    "https://developer.eventium.ai/plans-usage/",
}


@pytest.fixture(scope="module")
def metadata() -> dict:
    return tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))


def test_every_published_url_is_on_the_verified_list(metadata: dict):
    for name, url in metadata["project"]["urls"].items():
        assert url in VERIFIED_URLS, (
            f"project.urls.{name} = {url!r} has not been verified. Fetch it, confirm "
            "a 2xx, and add it to VERIFIED_URLS with the date — do not type a "
            "URL into package metadata."
        )


def test_no_known_dead_url_has_crept_back(metadata: dict):
    published = set(metadata["project"]["urls"].values())
    reintroduced = published & KNOWN_BAD_URLS
    assert not reintroduced, (
        f"these URLs do not exist and were removed once already: {sorted(reintroduced)}"
    )


def test_a_support_destination_is_published(metadata: dict):
    # A package with no way to report a problem is worse than one with a
    # plain contact form.
    urls = metadata["project"]["urls"]
    assert any(
        key.lower() in {"support", "issues", "bugtracker", "bug tracker"} for key in urls
    ), "no support or issues URL is published"


def test_the_legal_owner_is_named_in_the_authors(metadata: dict):
    project = metadata["project"]
    for field in ("authors", "maintainers"):
        entries = project.get(field) or []
        assert entries, f"{field} is empty"
        names = [entry.get("name") for entry in entries]
        emails = [entry.get("email") for entry in entries]
        assert LEGAL_OWNER in names, (
            f"{field} must name the legal owner {LEGAL_OWNER!r}, found {names}"
        )
        assert CONTACT_EMAIL in emails, (
            f"{field} must use the published contact address, found {emails}"
        )


def test_the_licence_names_the_legal_owner():
    licence = (PACKAGE_ROOT / "LICENSE").read_text(encoding="utf-8")
    assert "Apache License" in licence
    assert "Version 2.0, January 2004" in licence
    assert f"Copyright 2026 {LEGAL_OWNER}" in licence, (
        "the LICENSE copyright line must name the legal owner, not the product"
    )


def test_the_declared_licence_matches_the_file(metadata: dict):
    # A PEP 639 SPDX expression rather than the deprecated classifier: with
    # `license = {file = ...}` PyPI rendered an EMPTY License field, which is
    # the kind of metadata weakness nobody notices until after release.
    assert metadata["project"]["license"] == "Apache-2.0"
    # Membership, not equality. The previous `== ["LICENSE"]` pinned a
    # constant rather than the property it was protecting, so adding the
    # NOTICE that Apache-2.0 4(d) obliges us to ship broke this test instead
    # of being caught by it.
    license_files = metadata["project"]["license-files"]
    assert "LICENSE" in license_files
    classifiers = metadata["project"]["classifiers"]
    assert not any("License ::" in c for c in classifiers), (
        "a License:: classifier conflicts with a PEP 639 expression"
    )


def test_the_notice_ships_in_both_distributions(metadata: dict):
    # Apache-2.0 4(d) obliges a redistributor to propagate a NOTICE that is
    # present in the work. Writing the file is not what discharges that --
    # putting it in the artifact is. This package shipped a wheel with no
    # NOTICE while the licensing record called the item done, because the
    # record was written from the intent rather than from the artifact.
    notice = (PACKAGE_ROOT / "NOTICE").read_text(encoding="utf-8")
    assert f"Copyright 2026 {LEGAL_OWNER}" in notice
    assert "Apache License" in notice
    assert "eventium" in notice

    assert "NOTICE" in metadata["project"]["license-files"], (
        "the wheel carries NOTICE only if license-files lists it"
    )
    assert "/NOTICE" in metadata["tool"]["hatch"]["build"]["targets"]["sdist"]["include"]


def test_a_security_policy_exists_and_says_where_to_report():
    policy = (PACKAGE_ROOT / "docs" / "SECURITY.md").read_text(encoding="utf-8")
    assert "Reporting a vulnerability" in policy
    assert any(url in policy for url in VERIFIED_URLS), (
        "the security policy must point at a verified destination"
    )


def test_the_sdist_carries_the_licence_and_changelog(metadata: dict):
    include = metadata["tool"]["hatch"]["build"]["targets"]["sdist"]["include"]
    for required in ("/LICENSE", "/CHANGELOG.md", "/README.md"):
        assert required in include, f"{required} is missing from the sdist"


def test_the_readme_links_the_changelog_rather_than_a_dead_url():
    # There is no published changelog page, so the file in the distribution is
    # the changelog, and the README must reach it.
    readme = (PACKAGE_ROOT / "README.md").read_text(encoding="utf-8")
    assert "CHANGELOG.md" in readme
    for bad in KNOWN_BAD_URLS:
        assert bad not in readme, f"the README links {bad}, which does not exist"


# -- live ---------------------------------------------------------------


@pytest.mark.live
@pytest.mark.parametrize("url", sorted(VERIFIED_URLS))
def test_every_verified_url_still_answers(url: str):
    """Re-confirm the allow-list against the real web.

    A dead link in package metadata cannot be corrected after release, so this
    is worth running before every publish.
    """

    import urllib.error
    import urllib.request

    request = urllib.request.Request(  # noqa: S310 - allow-listed https URLs
        url, headers={"Accept": "*/*", "User-Agent": "eventium-sdk-metadata-check"}
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
            assert 200 <= response.status < 300, f"{url} answered {response.status}"
    except urllib.error.HTTPError as exc:  # pragma: no cover - only on a real break
        pytest.fail(
            f"{url} answered {exc.code}; it is published in package metadata and must "
            "exist"
        )
