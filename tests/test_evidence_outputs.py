"""Regression tests for the evidence output folders (generated-file manifest).

Before the fix ``tools/generate_evidence.py`` wrote straight into the output
folders and never removed anything. A normal run followed by a run on an
empty database left the old cleaning report, cleaned data, chart 06, chart 08
and the trend table next to the new metadata, so the folder looked like one
complete, consistent set of evidence when it was not.

The script now stages every output, commits it only after a successful run,
removes files that the previous run generated (by manifest and SHA-256) but
this run did not, never deletes files it did not generate, and records the
outputs it could not produce in ``not_generated``.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.app_config import AppConfig
from tests.helpers import SMALL_CSV, TempSystemTestCase, write_temp_config
from tools import generate_evidence as evidence_module
from tools.generate_evidence import METADATA_NAME, OUTPUT_CATEGORIES, generate_evidence

CLEANING_FILES = (
    "exports/cleaned_supermarket_data.csv",
    "exports/rejected_records.csv",
    "evidence/cleaning_report.csv",
    "evidence/cleaning_report.json",
    "evidence/duplicate_mode_comparison.csv",
    "evidence/standardised_item_names.csv",
)
ITEM_FILES = (
    "charts/06_cooccurrence_network.png",
    "charts/08_milk_monthly_trend.png",
    "evidence/analytics/milk_monthly_trend.csv",
)


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot_tree(root: Path) -> dict[str, bytes]:
    """Every file under ``root`` except the activity log (which records each run)."""
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and p.parent.name != "logs"
    }


class EvidenceManifestTests(TempSystemTestCase):
    """Evidence runs into ONE output folder, as a user would repeat them."""

    csv_text = SMALL_CSV

    def setUp(self) -> None:
        super().setUp()
        self.output = self.temp_dir / "evidence_out"

    def run_evidence(self, snapshot: Path | None = None, csv: Path | None = None) -> dict:
        return generate_evidence(
            self.services.config,
            "preserve",
            source_csv=csv or self.csv_path,
            database_snapshot=snapshot,
            output_root=self.output,
            benchmark_repeats=1,
        )

    def metadata(self) -> dict:
        return json.loads((self.output / "evidence" / METADATA_NAME).read_text(encoding="utf-8"))

    def assert_folder_matches_metadata(self) -> None:
        """Every generated file is listed with its real hash, and nothing listed is missing."""
        meta = self.metadata()
        self.assertEqual(meta["status"], "complete")
        listed = {entry["path"]: entry["sha256"] for entry in meta["generated_files"]}
        on_disk = {}
        for category in OUTPUT_CATEGORIES:
            for path in (self.output / category).rglob("*"):
                key = f"{category}/{path.relative_to(self.output / category).as_posix()}"
                if path.is_file() and key != f"evidence/{METADATA_NAME}" and ".preserved-" not in key:
                    on_disk[key] = sha(path)
        self.assertEqual(on_disk, listed)
        chart_keys = {key.split("/", 1)[1] for key in listed if key.startswith("charts/")}
        self.assertEqual(set(meta["charts"]), chart_keys)

    def delete_all_baskets(self) -> None:
        for basket in self.repo.search_baskets().basket_id:
            self.repo.delete_basket(basket)

    def test_first_run_manifest_matches_files(self) -> None:
        """EVD-08 First CSV run: the manifest lists exactly the files written, with correct SHA-256; nothing is reported as stale or preserved. Expected: folder = manifest, status 'complete', 8 charts minus none, not_generated has only the missing whole-milk pair."""
        summary = self.run_evidence()
        self.assertTrue(summary["passed"], summary["verification"].to_string())
        self.assert_folder_matches_metadata()
        meta = self.metadata()
        self.assertEqual(meta["removed_stale_files"], [])
        self.assertEqual(meta["preserved_user_files"], [])
        for key in CLEANING_FILES + ITEM_FILES:
            self.assertTrue((self.output / key).is_file(), key)
        self.assertEqual(len(meta["charts"]), 8)

    def test_repeated_run_same_folder(self) -> None:
        """EVD-09 Same data, same folder, twice: the file set is unchanged, no stale file, no preserved copy. Expected: identical key sets, removed/preserved/kept lists empty, folder = manifest."""
        self.run_evidence()
        first = {entry["path"] for entry in self.metadata()["generated_files"]}
        self.run_evidence()
        meta = self.metadata()
        self.assertEqual({entry["path"] for entry in meta["generated_files"]}, first)
        self.assertEqual(meta["removed_stale_files"], [])
        self.assertEqual(meta["preserved_user_files"], [])
        self.assertEqual(meta["kept_modified_files"], [])
        self.assertEqual(list(self.output.rglob("*.preserved-*")), [])
        self.assert_folder_matches_metadata()

    def test_normal_then_empty_database(self) -> None:
        """EVD-10 Normal CSV run, then an empty-database snapshot in the same folder: the old cleaning files, chart 06, chart 08 and the trend table are removed and the reason is recorded. Expected: those files absent, listed in removed_stale_files, not_generated explains them, folder = manifest."""
        self.run_evidence()
        self.delete_all_baskets()
        summary = self.run_evidence(snapshot=self.services.config.database_path)
        self.assertTrue(summary["passed"], summary["verification"].to_string())
        meta = self.metadata()
        for key in CLEANING_FILES + ITEM_FILES:
            with self.subTest(file=key):
                self.assertFalse((self.output / key).exists())
                self.assertIn(key, meta["removed_stale_files"])
        reasons = " ".join(entry["reason"] for entry in meta["not_generated"])
        self.assertIn("database snapshot", reasons)
        self.assertIn("no basket items", reasons)
        self.assertEqual(meta["data_source"], "database_snapshot")
        self.assertEqual(meta["table_counts"]["transactions"], 0)
        report = (self.output / "evidence" / "analysis_results.md").read_text(encoding="utf-8")
        self.assertIn("Outputs not generated for this data state", report)
        self.assert_folder_matches_metadata()

    def test_normal_then_crud_snapshot(self) -> None:
        """EVD-11 Normal CSV run, then a CRUD-modified snapshot in the same folder: CSV-only cleaning outputs are removed, the analytics reflect the edit, the source database is unchanged. Expected: cleaning files gone, 4 baskets, 'honey' counted, folder = manifest."""
        self.run_evidence()
        self.repo.delete_basket("B3-20150210")
        self.repo.add_item_to_basket("B1-20150105", "honey", 2, create_item=True)
        source = self.services.config.database_path
        before = sha(source)
        summary = self.run_evidence(snapshot=source)
        self.assertEqual(sha(source), before)
        self.assertTrue(summary["passed"], summary["verification"].to_string())
        for key in CLEANING_FILES:
            self.assertFalse((self.output / key).exists(), key)
        overview = (self.output / "evidence" / "analytics" / "overview_statistics.csv").read_text()
        self.assertIn("total_baskets,4", overview)
        popularity = (self.output / "evidence" / "analytics" / "item_popularity.csv").read_text()
        self.assertIn("honey", popularity)
        self.assert_folder_matches_metadata()

    def test_user_files_are_protected(self) -> None:
        """EVD-12 User files are never deleted or overwritten: unrelated notes, timestamped exports, a sibling screenshots folder, a user file at a generated path (kept as .preserved) and a generated file the user edited (kept). Expected: all user content still present byte for byte."""
        user_chart = self.output / "charts" / "01_top_items.png"
        user_chart.parent.mkdir(parents=True)
        user_chart.write_bytes(b"chart saved by the user before the first evidence run")
        notes = self.output / "evidence" / "my_notes.md"
        notes.parent.mkdir(parents=True)
        notes.write_text("user notes", encoding="utf-8")
        timestamped = self.output / "exports" / "item_popularity_20250101_101010.csv"
        timestamped.parent.mkdir(parents=True)
        timestamped.write_text("a,b\n1,2\n", encoding="utf-8")
        screenshot = self.output / "screenshots" / "01_dashboard.png"
        screenshot.parent.mkdir(parents=True)
        screenshot.write_bytes(b"real screenshot")

        self.run_evidence()
        preserved = list((self.output / "charts").glob("01_top_items.preserved-*.png"))
        self.assertEqual(len(preserved), 1)
        self.assertEqual(preserved[0].read_bytes(), b"chart saved by the user before the first evidence run")
        self.assertIn(f"charts/{preserved[0].name}", self.metadata()["preserved_user_files"])

        edited = self.output / "evidence" / "cleaning_report.csv"
        edited.write_text("edited by the user\n", encoding="utf-8")
        self.delete_all_baskets()
        self.run_evidence(snapshot=self.services.config.database_path)
        meta = self.metadata()
        self.assertEqual(edited.read_text(encoding="utf-8"), "edited by the user\n")
        self.assertIn("evidence/cleaning_report.csv", meta["kept_modified_files"])
        self.assertEqual(notes.read_text(encoding="utf-8"), "user notes")
        self.assertEqual(timestamped.read_text(encoding="utf-8"), "a,b\n1,2\n")
        self.assertEqual(screenshot.read_bytes(), b"real screenshot")
        self.assertTrue(preserved[0].exists())

    def test_failure_leaves_folder_unchanged(self) -> None:
        """EVD-13 A failure before the commit (report writing raises) leaves the output folder byte-identical to the previous complete run. Expected: RuntimeError raised; snapshot of every file equal before and after; metadata still 'complete'."""
        self.run_evidence()
        before = snapshot_tree(self.output)
        self.delete_all_baskets()
        with mock.patch.object(evidence_module, "_report_text", side_effect=RuntimeError("injected failure")):
            with self.assertRaises(RuntimeError):
                self.run_evidence(snapshot=self.services.config.database_path)
        self.assertEqual(snapshot_tree(self.output), before)
        self.assertEqual(self.metadata()["status"], "complete")

    def test_interrupted_commit_never_looks_complete(self) -> None:
        """EVD-14 A failure DURING the commit (a file copy fails) leaves metadata with status 'incomplete', and the next run recovers: stale files removed, no .preserved copies of generated files. Expected: status 'incomplete' after the failure; after a new run status 'complete' and folder = manifest."""
        self.run_evidence()
        self.delete_all_baskets()
        real_replace = evidence_module.os.replace
        calls = {"n": 0}

        def failing_replace(source, target):
            calls["n"] += 1
            if calls["n"] == 4:  # 1 = incomplete manifest, 2-3 = files, 4 = fails
                raise OSError("injected disk error")
            return real_replace(source, target)

        with mock.patch.object(evidence_module.os, "replace", side_effect=failing_replace):
            with self.assertRaises(OSError):
                self.run_evidence(snapshot=self.services.config.database_path)
        self.assertEqual(self.metadata()["status"], "incomplete")
        self.run_evidence(snapshot=self.services.config.database_path)
        self.assert_folder_matches_metadata()
        self.assertEqual(list(self.output.rglob("*.preserved-*")), [])
        for key in CLEANING_FILES + ITEM_FILES:
            self.assertFalse((self.output / key).exists(), key)

    def test_missing_pair_and_isolated_item(self) -> None:
        """EVD-15 Data without 'whole milk', where the top item never shares a basket: lift is None, chart 06 is not generated, and both are explained in not_generated. Expected: passed=True, no chart 06, two not_generated reasons."""
        csv = self.temp_dir / "data" / "single_items.csv"
        csv.write_text(
            "Member_number,Date,itemDescription\n1,05-01-2015,milk\n2,05-01-2015,milk\n3,06-01-2015,bread\n",
            encoding="utf-8",
        )
        summary = self.run_evidence(csv=csv)
        self.assertTrue(summary["passed"], summary["verification"].to_string())
        meta = self.metadata()
        self.assertIsNone(meta["lift_whole_milk_other_vegetables"])
        outputs = " ".join(entry["output"] for entry in meta["not_generated"])
        self.assertIn("chart 06", outputs)
        self.assertIn("lift(whole milk -> other vegetables)", outputs)
        self.assertFalse((self.output / "charts" / "06_cooccurrence_network.png").exists())
        self.assertTrue((self.output / "charts" / "08_milk_monthly_trend.png").exists())
        self.assert_folder_matches_metadata()


class ManifestSafetyTests(unittest.TestCase):
    def test_manifest_paths_cannot_escape(self) -> None:
        """EVD-16 A tampered manifest cannot make the script delete files outside the output folders. Expected: '..', absolute and unknown-category keys resolve to None; the outside file still exists after a run."""
        folder = Path(tempfile.mkdtemp(prefix="sbs_manifest_"))
        try:
            targets = {category: folder / "out" / category for category in OUTPUT_CATEGORIES}
            resolve = evidence_module._manifest_target
            self.assertIsNone(resolve("charts/../../victim.txt", targets))
            self.assertIsNone(resolve("charts//etc/passwd", targets))
            self.assertIsNone(resolve("logs/activity.log", targets))
            self.assertEqual(resolve("charts/a.png", targets), targets["charts"] / "a.png")

            victim = folder / "victim.txt"
            victim.write_text("keep", encoding="utf-8")
            csv = folder / "data.csv"
            csv.write_text(SMALL_CSV, encoding="utf-8")
            config = AppConfig.load(write_temp_config(folder, csv))
            targets["evidence"].mkdir(parents=True)
            tampered = {
                "status": "complete",
                "generated_files": [{"path": "charts/../../victim.txt", "sha256": sha(victim)}],
            }
            (targets["evidence"] / METADATA_NAME).write_text(json.dumps(tampered), encoding="utf-8")
            generate_evidence(config, source_csv=csv, output_root=folder / "out", benchmark_repeats=1)
            self.assertEqual(victim.read_text(encoding="utf-8"), "keep")
        finally:
            shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
