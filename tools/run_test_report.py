"""Run the whole unittest suite and write a test-result table.

Usage (from the project folder):
    python tools/run_test_report.py

Writes evidence/test_results.md and evidence/test_results.csv. The table is
built from the real run: a test is "Pass" only if unittest reports success.
A second table lists the problems fixed in the review round; its "Actual
result" column is also computed from this run (status of the linked tests).
The description and expected result come from each test's docstring, which
has the form "<ID> <description>. Expected: <expected result>".
"""

from __future__ import annotations

import csv
import platform
import sys
import time
import unittest
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from tools.environment_info import package_versions  # noqa: E402

# Problems found and fixed in the review round (see docs/DEVELOPMENT_NOTES.md section 4).
# Only the description is written here; the result column is filled from the test run.
PROBLEM_RECORDS = [
    {
        "problem": "P1 Restart after deleting all baskets re-imported the original CSV",
        "cause": "initialise() decided 'first run' only from an empty basket_items table",
        "change": "Persistent 'initialised' flag set in the same transaction as every import/edit "
        "(import_history also counts); startup_state distinguishes first run, user-emptied, failed "
        "import, missing CSV; failed first import is rolled back and reported",
        "tests": [
            "INIT-01",
            "INIT-02",
            "INIT-03",
            "INIT-04",
            "INIT-05",
            "INIT-06",
            "INIT-07",
            "INIT-08",
            "UI-14",
        ],
        "limits": "Deleting the database file still triggers a fresh first-run import (intended).",
    },
    {
        "problem": "P2 Stale recommendation, matrix and chart list shown/exported after data or filter changes",
        "cause": "Plain session_state values without the data state they were computed from",
        "change": "StoredResult stamps data_version, filter key and algorithm parameters; Export discards "
        "mismatches with a message and the report only includes a matching recommendation with its settings",
        "tests": ["STATE-01", "UI-09", "UI-11", "UI-12", "UI-13"],
        "limits": "Chart PNG files already saved on disk remain in charts/; only their download list is cleared.",
    },
    {
        "problem": "P3 Recommendation network did not always show the items in the table",
        "cause": "Network used the K strongest co-occurrence neighbours regardless of ranking metric and minimum",
        "change": "recommendation_subgraph() builds the star from the table rows; title, legend and caption "
        "state the ranking, Top-K, minimum and that edges are co-occurrence counts; empty table -> message; "
        "global network labelled separately",
        "tests": ["ALG-17", "ALG-18", "ALG-20", "ALG-21", "ALG-22", "UI-10"],
        "limits": "Edge labels are drawn only when at most 30 edges are shown (Top-K slider maximum is 30).",
    },
    {
        "problem": "P4 Evidence script used and could re-import the user database; hard-coded item names and benchmark values",
        "cause": "Script opened config database; --rebuild re-imported; graph edges accessed by literal keys",
        "change": "Temporary evidence database from the CSV (explicit --mode) or a read-only copy (--database); "
        "metadata JSON; items chosen from the data; safe pair access; independent plain-Python baseline",
        "tests": ["EVD-01", "EVD-02", "EVD-03", "EVD-04", "EVD-05", "EVD-06", "EVD-07", "REAL-06"],
        "limits": "Timing columns (benchmark, recommendation seconds) differ between runs by nature.",
    },
    {
        "problem": "P5 Large member numbers could overflow or lose digits",
        "cause": "No upper bound; the cleaner cast pd.to_numeric output to int64, so values above 2^63-1 silently "
        "became -9223372036854775808 (seen when running the original version)",
        "change": "Exact Python int conversion of digit strings, range 1..9223372036854775807, same rule for CSV and CRUD",
        "tests": ["VAL-03", "VAL-04", "CLEAN-15", "DB-31", "DB-32"],
        "limits": "Leading zeros are still accepted and removed ('0012' -> 12), as before.",
    },
    {
        "problem": "P6 Merging rows could exceed the observed_count limit of 1000",
        "cause": "Merges added counts in SQL without a check; schema had no upper bound",
        "change": "Global limit: checked before merges (replace item, move basket) and on import; "
        "transaction rolled back with an English message; schema CHECK <= 1000",
        "tests": ["DB-33", "DB-34", "DB-35", "DB-36", "DB-37", "DB-38", "INIT-06"],
        "limits": "See P10 for databases created before this change.",
    },
    {
        "problem": "P7 Custom SQL validator rejected or altered harmless queries",
        "cause": "Regex removed comments and searched keywords/semicolons inside string literals",
        "change": "Tokenising check that ignores literals, quoted identifiers and comments; query run unchanged; "
        "SQLite authorizer added to mode=ro and query_only",
        "tests": ["DB-28", "DB-29", "DB-39", "DB-40", "DB-41", "DB-42", "UI-08"],
        "limits": "Table-valued PRAGMA functions are refused by the authorizer (read-only but not needed).",
    },
    {
        "problem": "P8 Evidence folder mixed files from earlier runs (e.g. normal run then empty database left "
        "the old cleaning report, cleaned data, charts 06/08 and the trend table)",
        "cause": "The script wrote straight into the output folders and never removed anything; no list of "
        "which files belonged to which run",
        "change": "Outputs staged and committed only after success; manifest (path + SHA-256) in "
        "evidence_metadata.json; stale generated files removed only if unchanged; user files never deleted "
        "(overwritten ones renamed .preserved-<time>); not_generated lists skipped outputs with reasons; "
        "'incomplete' status during the commit; UI-saved charts get timestamped names",
        "tests": [
            "EVD-08",
            "EVD-09",
            "EVD-10",
            "EVD-11",
            "EVD-12",
            "EVD-13",
            "EVD-14",
            "EVD-15",
            "EVD-16",
            "UI-15",
        ],
        "limits": "Files from runs made BEFORE the manifest existed are not known to the script; they are "
        "kept, or renamed .preserved when a new file needs their name.",
    },
    {
        "problem": "P9 Reading package versions could stop evidence generation",
        "cause": "importlib.metadata.version() was called for every package (including Streamlit, which the "
        "script does not use) without handling PackageNotFoundError",
        "change": "tools/environment_info.py: 'Not installed' / 'Unavailable (<reason>)', never an invented "
        "version; core packages checked before import with a clear install message; Streamlit tests skip "
        "(reported Not Run) when Streamlit is missing",
        "tests": ["ENV-01", "ENV-02", "ENV-03", "ENV-04", "ENV-05", "ENV-06"],
        "limits": "Checked on Linux only.",
    },
    {
        "problem": "P10 Databases created before the observed_count <= 1000 CHECK kept the old table definition",
        "cause": "CREATE TABLE IF NOT EXISTS never changes an existing table",
        "change": "Start-up detects the old definition and rebuilds basket_items in one transaction (backup "
        "first, rows/sum/foreign keys verified, rollback on failure, no re-import, data_version unchanged); "
        "not upgraded (with a warning) if a stored count is above 1000",
        "tests": ["MIG-01", "MIG-02", "MIG-03", "MIG-04", "MIG-05"],
        "limits": "Only this one known schema change is upgraded; other hand-made schema changes are not detected.",
    },
]

COMMAND = "python tools/run_test_report.py  (same discovery as: python -m unittest discover -s tests -v)"


class RecordingResult(unittest.TextTestResult):
    """Text result that also remembers the outcome of every test."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.records: list[dict[str, str]] = []
        self._started: dict[str, float] = {}
        self.skipped_methods = 0

    def startTest(self, test) -> None:
        self._started[test.id()] = time.perf_counter()
        super().startTest(test)

    def _record(self, test, status: str, detail: str = "") -> None:
        doc = (test._testMethodDoc or "").strip().replace("\n", " ")
        test_id, _, rest = doc.partition(" ")
        description, _, expected = rest.partition("Expected:")
        seconds = time.perf_counter() - self._started.get(test.id(), time.perf_counter())
        self.records.append(
            {
                "test_id": test_id or test.id(),
                "test_method": test.id().replace("test_", "", 1),
                "description": description.strip().rstrip("."),
                "expected": expected.strip(),
                "actual": "As expected: all assertions passed." if status == "Pass" else detail,
                "status": status,
                "seconds": f"{seconds:.3f}",
            }
        )

    def addSuccess(self, test) -> None:
        super().addSuccess(test)
        self._record(test, "Pass")

    def addFailure(self, test, err) -> None:
        super().addFailure(test, err)
        self._record(test, "Fail", str(err[1]).splitlines()[0][:300])

    def addError(self, test, err) -> None:
        super().addError(test, err)
        self._record(test, "Error", f"{err[0].__name__}: {str(err[1])[:300]}")

    def addSkip(self, test, reason) -> None:
        super().addSkip(test, reason)
        if type(test).__name__ == "ModuleSkipped":  # SkipTest raised while importing a test module
            module = test.id().rsplit(".", 1)[-1] if "." in test.id() else test.id()
            source = PROJECT_ROOT / "tests" / f"{module.split('.')[-1]}.py"
            methods = source.read_text(encoding="utf-8").count("    def test_") if source.is_file() else 0
            self.skipped_methods += methods
            self.records.append(
                {
                    "test_id": f"{module.split('.')[-1]} (module)",
                    "test_method": test.id(),
                    "description": f"Whole module not run ({methods} test methods)",
                    "expected": "-",
                    "actual": f"Skipped: {reason}",
                    "status": "Not Run",
                    "seconds": "0.000",
                }
            )
            return
        self.skipped_methods += 1
        self._record(test, "Not Run", f"Skipped: {reason}")

    def addSubTest(self, test, subtest, outcome) -> None:
        super().addSubTest(test, subtest, outcome)
        if outcome is not None:
            failed = "Fail" if issubclass(outcome[0], test.failureException) else "Error"
            self._record(
                test, failed, f"{subtest._subDescription()}: {str(outcome[1]).splitlines()[0][:250]}"
            )


def problem_record_lines(records: list[dict[str, str]]) -> list[str]:
    """Problem table whose 'Actual result' comes from the statuses in this run."""
    status = {}
    for record in records:  # a test with a failed sub-test may appear twice: keep the worst status
        if status.get(record["test_id"]) in (None, "Pass"):
            status[record["test_id"]] = record["status"]
    lines = [
        "",
        "## Problems fixed in the review rounds (P1-P7 round 2, P8-P10 final round)",
        "",
        "| Original problem | Cause | Change | Linked tests | Actual result (this run) | Remaining limitation |",
        "|---|---|---|---|---|---|",
    ]
    for item in PROBLEM_RECORDS:
        results = [status.get(test_id, "Not Run") for test_id in item["tests"]]
        passed = results.count("Pass")
        failed = [f"{t}={r}" for t, r in zip(item["tests"], results) if r != "Pass"]
        actual = f"{passed}/{len(results)} Pass" + (f" ({', '.join(failed)})" if failed else "")
        cells = [
            item["problem"],
            item["cause"],
            item["change"],
            ", ".join(item["tests"]),
            actual,
            item["limits"],
        ]
        lines.append("| " + " | ".join(cell.replace("|", "\\|") for cell in cells) + " |")
    return lines


def main() -> int:
    suite = unittest.defaultTestLoader.discover(str(PROJECT_ROOT / "tests"), top_level_dir=str(PROJECT_ROOT))
    runner = unittest.TextTestRunner(verbosity=1, resultclass=RecordingResult)
    started = time.perf_counter()
    result = runner.run(suite)
    elapsed = time.perf_counter() - started

    records = sorted(
        result.records,
        key=lambda r: (
            r["test_id"].split("-")[0],
            int(r["test_id"].split("-")[-1]) if r["test_id"].split("-")[-1].isdigit() else 0,
        ),
    )
    evidence = PROJECT_ROOT / "evidence"
    evidence.mkdir(exist_ok=True)
    with (evidence / "test_results.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(records[0].keys()))
        writer.writeheader()
        writer.writerows(records)

    counts = {
        status: sum(1 for r in records if r["status"] == status) for status in ("Pass", "Fail", "Error")
    }
    executed = sum(counts.values())
    versions = package_versions()
    lines = [
        "# Automated Test Results",
        "",
        f"Generated by `python tools/run_test_report.py` on {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}.",
        "This file is written from the actual unittest run; it is not edited by hand.",
        "",
        "## Environment and summary",
        "",
        "| Item | Value |",
        "|---|---|",
        f"| Command | `{COMMAND}` |",
        f"| Python | {platform.python_version()} ({sys.executable}) |",
        f"| Operating system | {platform.system()} {platform.release()} ({platform.platform()}) |",
        *[f"| {name} | {version} |" for name, version in versions.items()],
        f"| Test methods executed | {executed} |",
        f"| Passed | {counts['Pass']} |",
        f"| Failed | {counts['Fail']} |",
        f"| Errors | {counts['Error']} |",
        f"| Skipped / not run (unverified) | {result.skipped_methods} |",
        f"| Total time | {elapsed:.1f} s |",
        "",
        "Only this operating system and Python version were used for this run; other systems are unverified.",
        "",
        "## Test results",
        "",
        "| Test ID | Test description | Expected result | Actual result | Status |",
        "|---|---|---|---|---|",
    ]
    for r in records:
        cells = [r["test_id"], r["description"], r["expected"], r["actual"], r["status"]]
        lines.append("| " + " | ".join(cell.replace("|", "\\|") for cell in cells) + " |")
    lines += problem_record_lines(records)
    (evidence / "test_results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nWrote {evidence / 'test_results.md'} ({len(records)} rows).")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
