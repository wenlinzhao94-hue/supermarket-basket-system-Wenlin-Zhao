"""Safe helpers for recording the Python environment (standard library only).

Used by ``generate_evidence.py`` and ``run_test_report.py``. Reading a
package version must never stop evidence generation, but a missing *core*
package (one the code imports) must still give a clear error.
"""

from __future__ import annotations

import importlib.util
from importlib import metadata
from typing import Callable, Iterable

# Imported by src/ and needed for evidence generation and the tests.
CORE_PACKAGES = ("pandas", "numpy", "matplotlib", "networkx")
# Needed only for the Streamlit interface (and its tests), not for evidence generation.
OPTIONAL_PACKAGES = ("streamlit",)

NOT_INSTALLED = "Not installed"
UNAVAILABLE = "Unavailable"


def missing_core_packages(
    packages: Iterable[str] = CORE_PACKAGES,
    find_spec: Callable[[str], object] = importlib.util.find_spec,
) -> list[str]:
    """Names of core packages that cannot be found by the import system."""
    missing = []
    for name in packages:
        try:
            if find_spec(name) is None:
                missing.append(name)
        except (ImportError, ValueError):
            missing.append(name)
    return missing


def core_dependency_error(missing: Iterable[str]) -> str:
    """Plain-English message for missing core packages."""
    names = ", ".join(missing)
    return (
        f"Missing required Python package(s): {names}. Evidence generation needs them. "
        "Activate the project's virtual environment and run: python -m pip install -r requirements.txt"
    )


def package_version(name: str, reader: Callable[[str], str] | None = None) -> str:
    """Installed version of ``name``; 'Not installed' or 'Unavailable (reason)' otherwise.

    ``reader`` defaults to ``importlib.metadata.version`` (looked up at call time).
    """
    read = reader or metadata.version
    try:
        version = read(name)
    except metadata.PackageNotFoundError:
        return NOT_INSTALLED
    except Exception as error:  # broken or unreadable metadata: report, never invent a version
        return f"{UNAVAILABLE} ({type(error).__name__}: {error})"
    if not version:
        return f"{UNAVAILABLE} (no version in package metadata)"
    return str(version)


def package_versions(
    names: Iterable[str] = CORE_PACKAGES + OPTIONAL_PACKAGES, reader: Callable[[str], str] | None = None
) -> dict[str, str]:
    """Versions of several packages, see ``package_version``."""
    return {name: package_version(name, reader) for name in names}
