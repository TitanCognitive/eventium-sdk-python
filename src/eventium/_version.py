"""Single source of the package version.

``pyproject.toml`` reads this file, and ``eventium.__version__`` re-exports it,
so a release cannot ship a wheel whose metadata and runtime disagree.
"""

__version__ = "0.1.4"
