#!/usr/bin/env python3
"""Check this package's pinned contract against the live one.

    python scripts/check_contract_drift.py
    python scripts/check_contract_drift.py --json

Exit codes: ``0`` no drift, ``1`` additive drift, ``2`` a breaking change,
``3`` the live contract could not be fetched.

This is a thin wrapper. The comparison itself lives in the shared pipeline at
``sdk/contract/pipeline/contract_lib.py`` and is the same code every Eventium
SDK runs, so "has the contract moved?" cannot be answered differently by two
languages. When the shared pipeline is not on disk -- the case for anyone who
installed the wheel rather than cloning the repository -- this falls back to
an equivalent comparison over the contract shipped inside the package, and
says which mode it used.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import eventium

PACKAGE_CONTRACT = Path(eventium.CONTRACT_PATH)
# sdk/python/scripts/this -> sdk/contract/pipeline
SHARED_PIPELINE = Path(__file__).resolve().parents[2] / "contract" / "pipeline"


def _load_shared():
    if not (SHARED_PIPELINE / "contract_lib.py").exists():
        return None
    sys.path.insert(0, str(SHARED_PIPELINE))
    import contract_lib  # noqa: PLC0415

    return contract_lib


def main(argv: "list[str] | None" = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="https://api.eventium.ai/api/openapi.json")
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)

    lib = _load_shared()
    if lib is None:
        print(
            f"shared pipeline not found at {SHARED_PIPELINE}; comparing with the packaged "
            "contract only",
            file=sys.stderr,
        )
        return _standalone(args)

    try:
        live = lib.fetch_live(args.url)
    except RuntimeError as exc:
        print(f"could not fetch the live contract: {exc}", file=sys.stderr)
        return 3

    result = lib.diff(eventium.contract_snapshot(), live)
    if args.as_json:
        print(json.dumps(result.to_dict(), indent=2))
    else:
        print(lib.render(result, verbose=args.verbose))
        print("  mode:   shared pipeline")
    return lib.exit_code_for(result)


def _standalone(args: argparse.Namespace) -> int:
    """A minimal operation-set comparison, for a wheel-only install.

    It reports added and removed operations but not the finer parameter-level
    classification, and says so, rather than implying the full check ran.
    """

    import urllib.error
    import urllib.request

    request = urllib.request.Request(  # noqa: S310 - fixed https URL
        args.url, headers={"Accept": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=40) as response:  # noqa: S310
            live = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, ValueError) as exc:
        print(f"could not fetch the live contract: {exc}", file=sys.stderr)
        return 3

    def keys(document: dict) -> set:
        found = set()
        for path, item in (document.get("paths") or {}).items():
            for method in item:
                if method.lower() in {"get", "post", "put", "patch", "delete"}:
                    found.add(f"{method.upper()} {path}")
        return found

    pinned = eventium.contract_snapshot()
    added = sorted(keys(live) - keys(pinned))
    removed = sorted(keys(pinned) - keys(live))
    report = {
        "mode": "standalone (operation set only)",
        "pinned_version": pinned.get("info", {}).get("version"),
        "live_version": live.get("info", {}).get("version"),
        "added": added,
        "removed": removed,
    }
    print(json.dumps(report, indent=2) if args.as_json else _render(report))
    if removed:
        return 2
    return 1 if added else 0


def _render(report: dict) -> str:
    lines = [
        "Eventium contract drift",
        "  pinned: {}".format(report["pinned_version"]),
        "  live:   {}".format(report["live_version"]),
        "  mode:   {}".format(report["mode"]),
    ]
    if report["removed"]:
        lines.append("  BREAKING - removed operations:")
        lines.extend(f"    - {item}" for item in report["removed"])
    if report["added"]:
        lines.append("  additive - new operations:")
        lines.extend(f"    - {item}" for item in report["added"])
    if not report["removed"] and not report["added"]:
        lines.append("  no drift in the operation set")
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
