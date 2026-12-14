"""Tests for ReportExporter and the AI-ready binary matrix."""

from __future__ import annotations

import io
import json
import unittest
import zipfile

import pandas as pd

from src.query_filters import BasketFilter
from tests.helpers import TempSystemTestCase


class ExportTests(TempSystemTestCase):
    def test_csv_columns_and_rows(self) -> None:
        """EXP-01 Filtered records export to CSV. Expected: file exists, same 7 columns and 10 rows when read back."""
        records = self.repo.search_records()
        path = self.services.exporter.export_dataframe(records, "filtered_records")
        self.assertTrue(path.exists())
        back = pd.read_csv(path)
        self.assertEqual(list(back.columns), list(records.columns))
        self.assertEqual(len(back), 10)

    def test_cleaned_rejected_and_report(self) -> None:
        """EXP-02 Cleaned data, rejected records and the cleaning report are exported. Expected: 11 cleaned rows; report CSV + JSON with raw_records = 11."""
        prepared = self.services.prepare_from_path(self.csv_path, "preserve")
        exporter = self.services.exporter
        cleaned = exporter.export_cleaned_data(prepared.result.valid_records)
        rejected = exporter.export_rejected_records(prepared.result.rejected_records)
        csv_path, json_path = exporter.export_cleaning_report(prepared.result.report)
        self.assertEqual(len(pd.read_csv(cleaned)), 11)
        self.assertEqual(
            list(pd.read_csv(rejected).columns),
            ["source_row", "Member_number", "Date", "itemDescription", "rejection_reason"],
        )
        report = pd.read_csv(csv_path).set_index("metric")["value"]
        self.assertEqual(str(report["raw_records"]), "11")
        self.assertEqual(json.loads(json_path.read_text())["unique_baskets"], 5)

    def test_report_bundle_and_zip(self) -> None:
        """EXP-03 Analytical report bundle and ZIP download. Expected: folder with 3 CSVs; ZIP lists the same 3 files."""
        tables = {
            "overview_statistics": self.services.exporter.overview_frame(self.analytics.overview()),
            "item_popularity": self.analytics.item_popularity(top_n=None),
            "monthly_trends": self.analytics.monthly_activity(),
        }
        folder = self.services.exporter.export_report_bundle(tables)
        self.assertEqual(
            sorted(p.name for p in folder.glob("*.csv")), sorted(f"{name}.csv" for name in tables)
        )
        archive = zipfile.ZipFile(io.BytesIO(self.services.exporter.zip_bytes(tables)))
        self.assertEqual(sorted(archive.namelist()), sorted(f"{name}.csv" for name in tables))

    def test_safe_file_names(self) -> None:
        """EXP-04 Unsafe characters in export names are replaced. Expected: no slashes or spaces in the file name."""
        path = self.services.exporter.export_dataframe(
            pd.DataFrame({"a": [1]}), "../bad name/<x>", timestamp=False
        )
        self.assertEqual(path.parent, self.services.config.exports_dir)
        self.assertNotIn("/", path.name)
        self.assertNotIn(" ", path.name)

    def test_binary_matrix(self) -> None:
        """EXP-05 AI-ready matrix contains only 0/1 values. Expected: 5 x 4, row sums = distinct items per basket, basket_id is the index."""
        matrix = self.algorithms.binary_matrix()
        self.assertEqual(matrix.shape, (5, 4))
        self.assertEqual(matrix.index.name, "basket_id")
        self.assertNotIn("basket_id", matrix.columns)
        self.assertTrue(set(pd.unique(matrix.values.ravel())).issubset({0, 1}))
        self.assertEqual(
            int(matrix.loc["B1-20150105"].sum()), 2
        )  # bread counted once despite observed_count 2
        self.assertEqual(int(matrix.values.sum()), 10)
        path = self.services.exporter.export_dataframe(matrix, "ai_ready_basket_matrix", index=True)
        back = pd.read_csv(path, index_col="basket_id")
        self.assertEqual(back.shape, (5, 4))

    def test_filtered_matrix_and_empty(self) -> None:
        """EXP-06 Matrix respects the filter; an empty scope gives an empty matrix. Expected: year 2014 -> 1 x 1; member 999 -> 0 rows."""
        self.assertEqual(self.algorithms.binary_matrix(BasketFilter(year=2014)).shape, (1, 1))
        self.assertEqual(len(self.algorithms.binary_matrix(BasketFilter(member_id=999))), 0)

    def test_recommendation_export(self) -> None:
        """EXP-07 Recommendation results export. Expected: CSV with selected_item, related_item, cooccurrence_count, support, confidence, lift."""
        graph = self.algorithms.build_from_database().graph
        table = self.algorithms.recommend(graph, "milk", 3).table
        back = pd.read_csv(self.services.exporter.export_dataframe(table, "recommendations"))
        for column in (
            "selected_item",
            "related_item",
            "cooccurrence_count",
            "support",
            "confidence",
            "lift",
        ):
            self.assertIn(column, back.columns)
        self.assertEqual(len(back), 3)


if __name__ == "__main__":
    unittest.main()
