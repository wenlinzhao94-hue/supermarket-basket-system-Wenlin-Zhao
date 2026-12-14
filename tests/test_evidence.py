"""Tests for tools/generate_evidence.py and tools/independent_baseline.py.

Before the fix the evidence script used (and with --rebuild re-imported) the
user's own database, accessed graph edges by literal item names and compared
results with typed-in benchmark numbers. It now builds a temporary evidence
database and compares with an independent recalculation from the CSV.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from src.app_config import AppConfig
from tests.helpers import PROJECT_ROOT, REAL_CSV, SMALL_CSV, TempSystemTestCase
from tools.generate_evidence import generate_evidence, main
from tools.independent_baseline import compute_baseline


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class EvidenceRealDataTests(unittest.TestCase):
    def setUp(self) -> None:
        self.output = Path(tempfile.mkdtemp(prefix="sbs_evd_"))
        self.config = AppConfig.load(PROJECT_ROOT / "config.json")

    def tearDown(self) -> None:
        shutil.rmtree(self.output, ignore_errors=True)

    def test_csv_mode_does_not_touch_user_database(self) -> None:
        """EVD-01 Evidence from the original CSV (preserve) passes every baseline check and never changes the user database. Expected: passed=True, metadata source/mode/sha recorded, user DB hash and mtime unchanged."""
        user_db = self.config.database_path
        before = (sha(user_db), user_db.stat().st_mtime_ns) if user_db.exists() else None
        summary = generate_evidence(self.config, "preserve", output_root=self.output, benchmark_repeats=1)
        after = (sha(user_db), user_db.stat().st_mtime_ns) if user_db.exists() else None
        self.assertEqual(before, after)
        self.assertTrue(summary["passed"], summary["verification"].to_string())
        meta = json.loads((self.output / "evidence" / "evidence_metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["data_source"], "csv")
        self.assertEqual(meta["duplicate_mode"], "preserve")
        self.assertEqual(meta["source_sha256"], sha(REAL_CSV))
        self.assertEqual(meta["data_version"], 1)
        report = (self.output / "evidence" / "analysis_results.md").read_text(encoding="utf-8")
        self.assertIn("Independently Calculated Dataset Baseline", report)
        self.assertNotIn("Published Dataset Figures", report)
        self.assertTrue((self.output / "charts" / "06_cooccurrence_network.png").exists())

    def test_remove_mode(self) -> None:
        """EVD-02 Evidence in remove mode is internally consistent and matches the independent remove-mode baseline. Expected: passed=True, observed_records 38006 from both sides."""
        summary = generate_evidence(self.config, "remove", output_root=self.output, benchmark_repeats=1)
        self.assertTrue(summary["passed"], summary["verification"].to_string())
        rows = summary["verification"].set_index("check")
        self.assertEqual(rows.loc["observed_records", "computed_by_system"], 38006)
        self.assertEqual(rows.loc["observed_records", "independent_baseline"], 38006)

    def test_rebuild_option_removed(self) -> None:
        """EVD-03 The old --rebuild option (which re-imported into the user database) no longer exists. Expected: argparse exits with an error."""
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            main(["--rebuild"])


class EvidenceSnapshotTests(TempSystemTestCase):
    """Evidence from a copy of a (CRUD-modified) database; the source file must stay unchanged."""

    csv_text = SMALL_CSV

    def setUp(self) -> None:
        super().setUp()
        self.output = self.temp_dir / "evidence_out"

    def run_evidence(self, snapshot: Path | None = None) -> dict:
        return generate_evidence(
            self.services.config,
            "preserve",
            source_csv=self.csv_path,
            database_snapshot=snapshot,
            output_root=self.output,
            benchmark_repeats=1,
        )

    def test_repeated_runs_are_identical(self) -> None:
        """EVD-04 Two runs on the same input give identical data outputs (timings excluded). Expected: verification, analytics CSVs, matrix and recommendations equal."""
        first = self.run_evidence()
        saved = {p.relative_to(self.output): p.read_bytes() for p in self.output.rglob("*.csv")}
        second = self.run_evidence()
        self.assertTrue(first["passed"] and second["passed"])
        for relative, content in saved.items():
            if relative.name in ("graph_build_benchmark.csv", "recommendations.csv"):
                continue  # contain measured times
            with self.subTest(file=str(relative)):
                self.assertEqual((self.output / relative).read_bytes(), content)
        recommendations = pd.read_csv(self.output / "evidence" / "algorithm" / "recommendations.csv")
        self.assertFalse(recommendations.empty)

    def test_crud_modified_snapshot(self) -> None:
        """EVD-05 Evidence from a CRUD-modified database reflects the edits, passes all consistency checks and leaves the source file unchanged. Expected: 4 baskets, new item counted, source hash unchanged, data_source 'database_snapshot'."""
        self.repo.delete_basket("B3-20150210")
        self.repo.add_item_to_basket("B1-20150105", "honey", 2, create_item=True)
        self.repo.update_observed_count("B2-20150105", "milk", 4)
        source = self.services.config.database_path
        before = sha(source)
        summary = self.run_evidence(snapshot=source)
        self.assertEqual(sha(source), before)
        self.assertTrue(summary["passed"], summary["verification"].to_string())
        meta = summary["metadata"]
        self.assertEqual(meta["data_source"], "database_snapshot")
        self.assertEqual(meta["data_version"], self.repo.data_version())
        overview = pd.read_csv(self.output / "evidence" / "analytics" / "overview_statistics.csv")
        values = dict(zip(overview.iloc[:, 0], overview.iloc[:, 1].astype(str)))
        self.assertEqual(values["total_baskets"], "4")
        popularity = pd.read_csv(self.output / "evidence" / "analytics" / "item_popularity.csv")
        self.assertIn("honey", set(popularity.item_name))
        self.assertFalse((self.output / "exports" / "cleaned_supermarket_data.csv").exists())

    def test_empty_snapshot_does_not_crash(self) -> None:
        """EVD-06 Evidence from a database whose baskets were all deleted completes without KeyError. Expected: passed=True, 0 baskets, no item-specific charts (06 and 08)."""
        for basket in self.repo.search_baskets().basket_id:
            self.repo.delete_basket(basket)
        summary = self.run_evidence(snapshot=self.services.config.database_path)
        self.assertTrue(summary["passed"], summary["verification"].to_string())
        charts = summary["metadata"]["charts"]
        self.assertNotIn("06_cooccurrence_network.png", charts)
        self.assertFalse(any(name.startswith("08_") for name in charts))
        self.assertEqual(summary["metadata"]["table_counts"]["transactions"], 0)


class IndependentBaselineTests(unittest.TestCase):
    def test_small_dataset_by_hand(self) -> None:
        """EVD-07 The independent baseline agrees with hand-calculated values for the small test CSV. Expected: 11 records, 5 baskets, 1 duplicate, 10 aggregated rows, 2 standardised names; remove mode keeps 10 records."""
        folder = Path(tempfile.mkdtemp(prefix="sbs_base_"))
        try:
            path = folder / "small.csv"
            path.write_text(SMALL_CSV, encoding="utf-8")
            base = compute_baseline(path)
            self.assertEqual(
                (base["observed_records"], base["total_baskets"], base["exact_duplicate_records"]), (11, 5, 1)
            )
            self.assertEqual(base["basket_item_rows"], 10)
            self.assertEqual(base["records_name_standardised"], 2)  # 'Bread' and '  EGGS'
            self.assertEqual(compute_baseline(path, "remove")["observed_records"], 10)
        finally:
            shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
