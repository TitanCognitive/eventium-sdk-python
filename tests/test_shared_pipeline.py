"""The shared contract pipeline, and this package's copy of the contract.

These tests are what make "one authoritative contract" true rather than
aspirational. They skip rather than fail when the shared pipeline is not on
disk, because the same suite runs against an installed wheel where only the
vendored copy exists.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

import eventium

SHARED = Path(__file__).resolve().parents[2] / "contract" / "pipeline"
AUTHORITATIVE = Path(__file__).resolve().parents[2] / "contract" / "openapi.json"
LOCK = Path(__file__).resolve().parents[2] / "contract" / "contract.lock.json"

shared_only = pytest.mark.skipif(
    not (SHARED / "contract_lib.py").exists(),
    reason="shared pipeline is not on disk (wheel-only install)",
)


@pytest.fixture(scope="module")
def lib():
    if not (SHARED / "contract_lib.py").exists():
        pytest.skip("shared pipeline is not on disk")
    sys.path.insert(0, str(SHARED))
    import contract_lib

    return contract_lib


@shared_only
def test_the_vendored_contract_is_byte_identical_to_the_authoritative_one():
    vendored = Path(eventium.CONTRACT_PATH).read_bytes()
    authoritative = AUTHORITATIVE.read_bytes()
    assert hashlib.sha256(vendored).hexdigest() == hashlib.sha256(authoritative).hexdigest(), (
        "the contract inside the package has diverged from "
        "sdk/contract/openapi.json; run pin_contract.py --sync-vendored"
    )


@shared_only
def test_the_lock_file_describes_the_snapshot_on_disk(lib):
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    document = json.loads(AUTHORITATIVE.read_text(encoding="utf-8"))
    assert lock["contract_version"] == document["info"]["version"]
    assert lock["canonical_sha256"] == lib.digest(document)
    assert lock["file_sha256"] == lib.raw_digest(AUTHORITATIVE.read_bytes())
    assert lock["path_count"] == len(document["paths"])


@shared_only
def test_the_lock_file_records_provenance(lib):
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    assert lock["source_url"] == "https://api.eventium.ai/api/openapi.json"
    assert lock["pinned_at"].endswith("Z")
    # A 40-hex gateway commit, or empty when /api/health was unreachable at
    # pin time -- never a placeholder.
    assert lock["gateway_commit"] == "" or len(lock["gateway_commit"]) == 40


@shared_only
def test_the_inventory_matches_what_the_sdk_believes(lib):
    inventory = lib.inventory(eventium.contract_snapshot())
    assert inventory["contract_version"] == eventium.contract_version()
    assert inventory["operation_count"] == 42
    assert inventory["path_count"] == 37
    # All three new operations are developer tier, which is what makes them
    # wrappable rather than excludable under this package's own rule.
    assert inventory["tiers"] == {"auth_flow": 9, "developer": 30, "public": 3}
    # BearerAuth is GONE from the re-pinned contract, and that is the
    # upstream fix for the finding that started this work: the vendored
    # contract used to advertise a credential production refuses, while a
    # test asserted its PRESENCE. The gateway at bab89f9 no longer declares
    # it, so this assertion now records the corrected state rather than the
    # defect.
    assert inventory["security_schemes"] == ["ApiKeyAuth"]
    assert inventory["servers"] == ["https://api.eventium.ai"]


@shared_only
def test_a_canonical_digest_ignores_key_order_but_not_content(lib):
    document = eventium.contract_snapshot()
    reordered = json.loads(json.dumps(document, sort_keys=True))
    assert lib.digest(document) == lib.digest(reordered)

    mutated = json.loads(json.dumps(document))
    mutated["info"]["version"] = "2099-01-01"
    assert lib.digest(document) != lib.digest(mutated)


# -- drift classification ---------------------------------------------


@shared_only
def test_an_identical_contract_is_clean(lib):
    document = eventium.contract_snapshot()
    result = lib.diff(document, document)
    assert result.clean is True
    assert lib.exit_code_for(result) == 0


@shared_only
def test_a_removed_operation_is_breaking(lib):
    pinned = eventium.contract_snapshot()
    live = json.loads(json.dumps(pinned))
    del live["paths"]["/api/me/scopes"]
    result = lib.diff(pinned, live)
    assert result.removed == ["GET /api/me/scopes"]
    assert result.breaking
    assert lib.exit_code_for(result) == 2


@shared_only
def test_a_new_operation_is_additive(lib):
    pinned = eventium.contract_snapshot()
    live = json.loads(json.dumps(pinned))
    live["paths"]["/api/projects"] = {
        "get": {
            "x-eventium-tier": "developer",
            "summary": "List projects",
            "responses": {"200": {}},
        }
    }
    result = lib.diff(pinned, live)
    assert result.added == ["GET /api/projects"]
    assert not result.breaking
    assert lib.exit_code_for(result) == 1


@shared_only
def test_a_newly_required_parameter_is_breaking(lib):
    pinned = eventium.contract_snapshot()
    live = json.loads(json.dumps(pinned))
    live["paths"]["/api/me/capabilities"]["get"]["parameters"] = [
        {"name": "workspace_id", "in": "query", "required": True, "schema": {"type": "string"}}
    ]
    result = lib.diff(pinned, live)
    assert lib.exit_code_for(result) == 2
    assert any("newly required" in reason for reason in result.breaking)


@shared_only
def test_a_relaxed_requirement_is_additive_not_breaking(lib):
    pinned = eventium.contract_snapshot()
    live = json.loads(json.dumps(pinned))
    for parameter in live["paths"]["/api/api-keys/{key_id}"]["delete"]["parameters"]:
        if parameter.get("name") == "key_id":
            parameter["required"] = False
    result = lib.diff(pinned, live)
    assert lib.exit_code_for(result) == 1


@shared_only
def test_a_newly_required_body_field_is_breaking(lib):
    pinned = eventium.contract_snapshot()
    live = json.loads(json.dumps(pinned))
    schema = live["paths"]["/api/chat/threads"]["post"]["requestBody"]["content"][
        "application/json"
    ]["schema"]
    schema["required"] = sorted(set(schema["required"]) | {"workspace_id"})
    result = lib.diff(pinned, live)
    assert lib.exit_code_for(result) == 2
    assert any("newly required body" in reason for reason in result.breaking)


@shared_only
def test_a_security_change_is_breaking(lib):
    pinned = eventium.contract_snapshot()
    live = json.loads(json.dumps(pinned))
    live["paths"]["/api/health"]["get"]["security"] = [{"ApiKeyAuth": []}]
    result = lib.diff(pinned, live)
    assert lib.exit_code_for(result) == 2
    assert any("security changed" in reason for reason in result.breaking)


@shared_only
def test_an_operation_leaving_the_developer_contract_is_breaking(lib):
    pinned = eventium.contract_snapshot()
    live = json.loads(json.dumps(pinned))
    live["paths"]["/api/mcp/tools"]["get"]["x-eventium-tier"] = "internal"
    result = lib.diff(pinned, live)
    assert lib.exit_code_for(result) == 2


@shared_only
def test_a_new_optional_parameter_is_additive(lib):
    pinned = eventium.contract_snapshot()
    live = json.loads(json.dumps(pinned))
    live["paths"]["/api/chat/threads"]["get"]["parameters"] = [
        {"name": "limit", "in": "query", "required": False, "schema": {"type": "integer"}}
    ]
    result = lib.diff(pinned, live)
    assert lib.exit_code_for(result) == 1
    assert any("new optional" in reason for reason in result.additive)


@shared_only
def test_the_drift_report_renders_without_the_network(lib):
    pinned = eventium.contract_snapshot()
    live = json.loads(json.dumps(pinned))
    del live["paths"]["/api/skills"]
    text = lib.render(lib.diff(pinned, live))
    assert "BREAKING" in text
    assert "/api/skills" in text


@shared_only
def test_the_offline_drift_cli_agrees_with_the_library(tmp_path: Path):
    import subprocess

    pinned = eventium.contract_snapshot()
    live = json.loads(json.dumps(pinned))
    live["paths"].pop("/api/skills")
    target = tmp_path / "live.json"
    target.write_text(json.dumps(live), encoding="utf-8")

    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [
            sys.executable,
            str(SHARED / "check_drift.py"),
            "--offline",
            "--against",
            str(target),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2, result.stderr
    assert "/api/skills" in result.stdout

@shared_only
def test_the_c_embedding_is_not_stale(lib):
    """The C SDK embeds the contract as a COMMITTED GENERATED artifact.

    `sdk/c/src/generated/contract.c` is produced by `cmake/generate_contract.py`
    and committed, so a consumer building from a release tarball needs no
    Python. `sdk/cpp` has no contract of its own and links C's accessor, so both
    languages read this one file.

    WHY THIS TEST EXISTS. On 2026-12-02 the shared contract was re-pinned from
    34/39 to 37/42 and `openapi.json` was re-vendored into nine language trees.
    This embedding is not one of them -- it is generated, not copied -- and it
    was not regenerated. Nothing noticed, because:

      * `sdk/c/tests/test_contract.c` asserted `paths == 34` and the EMBEDDED
        document still had 34, so the pin and the artifact were stale TOGETHER
        and the test passed;
      * neither the C nor the C++ test compares the embedding to the canonical
        document at all, unlike `typescript/test/contract.test.ts`, which
        asserts `digest(VENDORED) == digest(AUTHORITATIVE)`.

    A test that agrees with a stale artifact is worse than no test: it reports
    coverage. This asserts the one fact neither language could check for itself,
    and it lives in Python because that is an environment where it can actually
    run -- c and cpp need CMake, which is not installed on the maintainer
    machine, so a guard written in C would have been unrunnable here and an
    unrunnable check is not a pass.

    The digest compared is the generator's own `source sha256`, which it takes
    over the ORIGINAL file bytes specifically so that it matches the lock. That
    makes this a comparison of two recorded values rather than a recomputation,
    which is the point: if the generator ever stops agreeing with the lock, that
    is the defect.
    """

    import re

    # parents[2] is `sdk/`: tests -> python -> sdk. parents[3] would be the
    # repository root, which is the off-by-one this test made on its first run
    # -- and it FAILED rather than skipping, which is why it was caught in one
    # step. A guard that cannot find its subject must not pass.
    root = Path(__file__).resolve().parents[2]
    generated = root / "c" / "src" / "generated" / "contract.c"
    assert generated.is_file(), "the C embedding is missing at %s" % generated

    text = generated.read_text(encoding="utf-8")
    recorded = re.search(r"source sha256\s*:\s*([0-9a-f]{64})", text)
    assert recorded, "the generated C file records no source sha256 to compare"

    lock = json.loads(
        (root / "contract" / "contract.lock.json").read_text(encoding="utf-8")
    )
    assert recorded.group(1) == lock["file_sha256"], (
        "the C embedding was generated from a DIFFERENT contract than the lock "
        "pins: embedding says %s, lock says %s. Regenerate with\n"
        "  python sdk/c/cmake/generate_contract.py --contract sdk/contract/openapi.json "
        "--output sdk/c/src/generated/contract.c"
        % (recorded.group(1)[:12], lock["file_sha256"][:12])
    )

    # Guard the guard: a digest match with the wrong path count would mean the
    # recorded digest is decorative. Decode the byte array and count.
    numbers = [int(x, 0) for x in re.findall(r"0x[0-9a-fA-F]{2}", text)]
    document = json.loads(bytes(numbers).rstrip(bytes([0])).decode("utf-8"))
    assert len(document["paths"]) == lock["path_count"], (
        "the embedding's digest matches the lock but its path count does not: "
        "%d embedded vs %d pinned" % (len(document["paths"]), lock["path_count"])
    )
