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
    # 39 until the contract pin was refreshed on 2026-11-29: 37 paths,
    # 42 operations. The three added paths were published 2026-11-20.
    assert inventory["operation_count"] == 42
    assert inventory["path_count"] == 37
    # developer was 27 until the pin refresh: the three paths published
    # 2026-11-20 are all developer-tier.
    assert inventory["tiers"] == {"auth_flow": 9, "developer": 30, "public": 3}
    # BearerAuth was removed from the published contract: measured in
    # production, a Bearer credential returns 401 "Bearer compatibility
    # has expired. Exchange it through /api/auth/session." The SDK no
    # longer offers that credential either (see _base.py).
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
