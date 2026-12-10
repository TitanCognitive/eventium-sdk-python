"""Executable evidence for the Python versions this package claims.

`requires-python = ">=3.9"` and the trove classifiers are a promise. mypy 2.x
refuses to analyse a target below 3.10, so the promise cannot be checked by
type-checking alone, and a classifier nobody verified is exactly the kind of
unbacked claim this SDK is meant not to make.

So it is checked two ways that do not need a 3.9 interpreter present:

* every module parses under ``ast.parse(..., feature_version=(3, 9))``, which
  rejects syntax newer than 3.9 — match statements, PEP 604 unions outside a
  string annotation, PEP 695 generics;
* no import names a module or symbol that only exists in 3.10 or later.

Running the suite on a real 3.9 interpreter is still the better test, and the
CI matrix does that. These two keep the claim honest in the meantime.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path
from typing import List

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
SOURCE_ROOT = PACKAGE_ROOT / "src" / "eventium"
SOURCE_FILES = sorted(SOURCE_ROOT.rglob("*.py"))
EXAMPLE_FILES = sorted((PACKAGE_ROOT / "docs" / "examples").glob("*.py"))

MINIMUM = (3, 9)

#: Stdlib modules that do not exist before 3.11. Importing one would make the
#: declared floor a lie.
TOO_NEW_MODULES = {
    "tomllib": (3, 11),
    "exceptiongroup": (3, 11),
    "asyncio.taskgroups": (3, 11),
    "enum.StrEnum": (3, 11),
}


def test_the_declared_floor_is_the_one_this_file_checks():
    metadata = tomllib.loads((PACKAGE_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert metadata["project"]["requires-python"] == ">={}.{}".format(*MINIMUM)


def test_classifiers_match_the_declared_floor():
    metadata = tomllib.loads((PACKAGE_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    classifiers = metadata["project"]["classifiers"]
    versions = sorted(
        tuple(int(part) for part in c.rsplit(" ", 1)[1].split("."))
        for c in classifiers
        if c.startswith("Programming Language :: Python :: 3.")
    )
    assert versions, "no per-version classifiers declared"
    assert versions[0] == MINIMUM, (
        f"the lowest classifier {versions[0]} disagrees with requires-python"
    )
    # No gaps: a classifier list that skips a version in the middle claims
    # something nobody meant.
    expected = [(3, minor) for minor in range(MINIMUM[1], versions[-1][1] + 1)]
    assert versions == expected


@pytest.mark.parametrize("path", SOURCE_FILES, ids=lambda p: p.name)
def test_every_module_parses_as_python_39(path: Path):
    source = path.read_text(encoding="utf-8")
    try:
        ast.parse(source, filename=str(path), feature_version=MINIMUM)
    except SyntaxError as exc:  # pragma: no cover - only on a real regression
        pytest.fail(
            f"{path.relative_to(PACKAGE_ROOT)} uses syntax newer than Python "
            f"{MINIMUM[0]}.{MINIMUM[1]}: {exc.msg} (line {exc.lineno})"
        )


@pytest.mark.parametrize("path", EXAMPLE_FILES, ids=lambda p: p.name)
def test_every_published_example_parses_as_python_39(path: Path):
    ast.parse(path.read_text(encoding="utf-8"), filename=str(path), feature_version=MINIMUM)


def _imported_modules(tree: ast.AST) -> List[str]:
    names: List[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
            names.extend(f"{node.module}.{a.name}" for a in node.names)
    return names


@pytest.mark.parametrize("path", SOURCE_FILES, ids=lambda p: p.name)
def test_no_module_imports_something_newer_than_the_floor(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for name in _imported_modules(tree):
        introduced = TOO_NEW_MODULES.get(name)
        assert introduced is None or introduced <= MINIMUM, (
            "{} imports {!r}, which needs Python {}.{}".format(
                path.name, name, *(introduced or MINIMUM)
            )
        )


def test_the_only_runtime_dependency_is_httpx():
    metadata = tomllib.loads((PACKAGE_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    dependencies = metadata["project"]["dependencies"]
    assert len(dependencies) == 1, (
        f"a new runtime dependency was added: {dependencies}. Every dependency is a "
        "version conflict someone else has to resolve."
    )
    assert dependencies[0].startswith("httpx")


def test_the_package_imports_on_the_interpreter_running_the_suite():
    import eventium

    assert eventium.__version__
    assert sys.version_info >= MINIMUM
