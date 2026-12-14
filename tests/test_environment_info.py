"""Regression tests for reading package versions (tools/environment_info.py).

Before the fix the evidence script called ``importlib.metadata.version`` for
every package, including Streamlit, which evidence generation does not need.
A missing package raised ``PackageNotFoundError`` and stopped the run; a
missing core package ended in an ImportError traceback.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
import venv
from importlib import metadata
from pathlib import Path
from unittest import mock

from tests.helpers import SMALL_CSV, TempSystemTestCase
from tools import environment_info
from tools.environment_info import (
    CORE_PACKAGES,
    NOT_INSTALLED,
    UNAVAILABLE,
    core_dependency_error,
    missing_core_packages,
    package_version,
    package_versions,
)
from tools.generate_evidence import generate_evidence

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def reader_without(*missing: str):
    """A metadata.version replacement that reports the given packages as not installed."""

    real_version = metadata.version  # bound now, so patching metadata.version later cannot recurse

    def read(name: str) -> str:
        if name in missing:
            raise metadata.PackageNotFoundError(name)
        return real_version(name)

    return read


class PackageVersionTests(unittest.TestCase):
    def test_all_installed(self) -> None:
        """ENV-01 All required packages installed: the real version from package metadata is returned. Expected: equal to importlib.metadata.version for each core package."""
        versions = package_versions(CORE_PACKAGES)
        for name in CORE_PACKAGES:
            self.assertEqual(versions[name], metadata.version(name))

    def test_package_not_found(self) -> None:
        """ENV-02 PackageNotFoundError is reported as 'Not installed' instead of crashing. Expected: 'Not installed'."""
        self.assertEqual(package_version("streamlit", reader_without("streamlit")), NOT_INSTALLED)
        self.assertEqual(package_version("no-such-package-sbs-test"), NOT_INSTALLED)

    def test_version_unreadable(self) -> None:
        """ENV-03 Other read failures and empty metadata give 'Unavailable' with the reason; no version is invented. Expected: 'Unavailable (OSError: disk error)' and 'Unavailable (no version ...)'."""

        def broken(name: str) -> str:
            raise OSError("disk error")

        self.assertEqual(package_version("pandas", broken), f"{UNAVAILABLE} (OSError: disk error)")
        self.assertTrue(package_version("pandas", lambda name: "").startswith(UNAVAILABLE))

    def test_core_dependency_missing_message(self) -> None:
        """ENV-04 A missing core package is detected and named in a clear message with the install command. Expected: ['networkx'] detected; message names it and 'pip install -r requirements.txt'."""

        def find_spec(name: str):
            return None if name == "networkx" else object()

        missing = missing_core_packages(CORE_PACKAGES, find_spec)
        self.assertEqual(missing, ["networkx"])
        message = core_dependency_error(missing)
        self.assertIn("networkx", message)
        self.assertIn("python -m pip install -r requirements.txt", message)
        self.assertEqual(missing_core_packages(CORE_PACKAGES), [])  # this environment has them all

    def test_core_dependency_missing_real_interpreter(self) -> None:
        """ENV-05 Running tools/generate_evidence.py with a Python that has none of the requirements stops with the clear message, not a traceback. Expected: exit code 1, message lists pandas, numpy, matplotlib, networkx; no 'Traceback'."""
        folder = Path(tempfile.mkdtemp(prefix="sbs_bare_venv_"))
        try:
            venv.EnvBuilder(with_pip=False, system_site_packages=False).create(folder)
            python = folder / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
            result = subprocess.run(
                [
                    str(python),
                    str(PROJECT_ROOT / "tools" / "generate_evidence.py"),
                    "--output-dir",
                    str(folder),
                ],
                capture_output=True,
                text=True,
                timeout=120,
                cwd=str(folder),
            )
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn(
                "Missing required Python package(s): pandas, numpy, matplotlib, networkx", result.stderr
            )
            self.assertNotIn("Traceback", result.stderr)
        finally:
            shutil.rmtree(folder, ignore_errors=True)


class OptionalPackageMissingTests(TempSystemTestCase):
    csv_text = SMALL_CSV

    def test_evidence_without_streamlit(self) -> None:
        """ENV-06 Evidence generation completes when Streamlit (needed only by the web interface) is not installed, and records it honestly. Expected: passed=True, packages['streamlit'] == 'Not installed', core versions real."""
        with mock.patch.object(environment_info.metadata, "version", side_effect=reader_without("streamlit")):
            summary = generate_evidence(
                self.services.config,
                source_csv=self.csv_path,
                output_root=self.temp_dir / "out",
                benchmark_repeats=1,
            )
        self.assertTrue(summary["passed"], summary["verification"].to_string())
        packages = summary["metadata"]["packages"]
        self.assertEqual(packages["streamlit"], NOT_INSTALLED)
        self.assertEqual(packages["pandas"], metadata.version("pandas"))


if __name__ == "__main__":
    unittest.main()
