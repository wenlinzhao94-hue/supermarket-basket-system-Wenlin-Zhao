"""End-to-end tests, including verification on the real coursework dataset.

The real-data tests copy nothing and change nothing: they read the original
CSV and write only to a temporary database.
"""

from __future__ import annotations

import unittest

import pandas as pd

from src.query_filters import BasketFilter
from tests.helpers import REAL_CSV, SMALL_CSV, TempSystemTestCase
from tools.independent_baseline import compute_baseline


class PipelineTests(TempSystemTestCase):
    def test_full_pipeline(self) -> None:
        """INT-01 CSV -> cleaning -> database -> SQL -> analytics -> graph -> recommendation -> chart -> export. Expected: every stage returns consistent results."""
        overview = self.analytics.overview()
        self.assertEqual(overview["total_baskets"], 5)
        sql_rows = self.db.run_read_only_query("SELECT COUNT(*) AS n FROM basket_items")
        self.assertEqual(int(sql_rows.loc[0, "n"]), overview["basket_item_rows"])
        graph = self.algorithms.build_from_database().graph
        self.assertEqual(graph.graph["total_baskets"], overview["total_baskets"])
        recommendation = self.algorithms.recommend(graph, "bread", 3)
        self.assertEqual(recommendation.table.iloc[0]["related_item"], "milk")
        self.assertAlmostEqual(recommendation.table.iloc[0]["confidence"], 1.0)
        chart = self.services.charts.save(
            self.services.charts.item_pairs_chart(self.algorithms.top_pairs(graph, 10)), "pairs.png"
        )
        self.assertTrue(chart.exists())
        export = self.services.exporter.export_dataframe(recommendation.table, "recommendations")
        self.assertEqual(len(pd.read_csv(export)), len(recommendation.table))
        log_text = self.services.logger.log_path.read_text(encoding="utf-8")
        for action in ("DATA_LOAD", "DATA_CLEAN", "DATA_IMPORT", "ALGORITHM", "CHART", "EXPORT"):
            self.assertIn(action, log_text)

    def test_results_update_after_crud(self) -> None:
        """INT-02 After CRUD edits, statistics, graph, recommendations and exports agree. Expected: new pair butter-bread appears everywhere."""
        basket = self.repo.create_basket(2, "2015-03-15", "butter", 1)
        self.repo.add_item_to_basket(basket, "bread", 2)
        overview = self.analytics.overview()
        self.assertEqual((overview["total_baskets"], overview["total_observed_records"]), (6, 14))
        graph = self.algorithms.build_from_database().graph
        self.assertEqual(graph["bread"]["butter"]["weight"], 1)
        related = self.algorithms.recommend(graph, "butter", 10).table
        self.assertIn("bread", list(related["related_item"]))
        sql_pairs = self.analytics.item_pairs_sql(top_n=None)
        self.assertEqual(len(sql_pairs), graph.number_of_edges())
        matrix = self.algorithms.binary_matrix()
        self.assertEqual(int(matrix.loc[basket].sum()), 2)
        self.assertIn("2015-03", list(self.analytics.monthly_activity()["month"]))

    def test_log_does_not_contain_whole_dataset(self) -> None:
        """INT-03 The activity log records actions, not full data. Expected: log mentions counts but contains no raw CSV lines."""
        log_text = self.services.logger.log_path.read_text(encoding="utf-8")
        self.assertNotIn("1,05-01-2015,milk", log_text)
        self.assertIn("DATA_IMPORT", log_text)


class RealDatasetTests(TempSystemTestCase):
    """Verification against the coursework baseline figures, which tools/independent_baseline.py also recalculates from the CSV."""

    csv_text = REAL_CSV.read_text(encoding="utf-8") if REAL_CSV.exists() else SMALL_CSV

    def setUp(self) -> None:
        if not REAL_CSV.exists():
            self.skipTest("Real dataset not found in data/")
        super().setUp()

    def test_cleaning_report_real(self) -> None:
        """REAL-01 Cleaning report on the real CSV (default mode). Expected: 38,765 raw, 0 rejected, 0 missing, 759 duplicates, 38,006 if removed, 2014-01-01..2015-12-30."""
        report = self.services.prepare_from_path(self.csv_path, "preserve").result.report
        self.assertEqual(report["raw_records"], 38765)
        self.assertEqual(report["rejected_records"], 0)
        self.assertEqual(report["missing_values"], 0)
        self.assertEqual(report["invalid_dates"], 0)
        self.assertEqual(report["exact_duplicate_records"], 759)
        self.assertEqual(report["retained_records_if_remove"], 38006)
        self.assertEqual((report["date_min"], report["date_max"]), ("2014-01-01", "2015-12-30"))

    def test_database_statistics_real(self) -> None:
        """REAL-02 Database statistics on the real data. Expected: 38,765 records, 3,898 members, 167 items, 14,963 baskets, 38,006 basket-item rows."""
        o = self.analytics.overview()
        self.assertEqual(
            (
                o["total_observed_records"],
                o["unique_members"],
                o["unique_items"],
                o["total_baskets"],
                o["basket_item_rows"],
            ),
            (38765, 3898, 167, 14963, 38006),
        )

    def test_graph_real(self) -> None:
        """REAL-03 Co-occurrence graph on the real data. Expected: 167 nodes, 6,260 edges; other vegetables-whole milk 222, rolls/buns-whole milk 209, soda-whole milk 174."""
        graph = self.algorithms.build_from_database().graph
        self.assertEqual((graph.number_of_nodes(), graph.number_of_edges()), (167, 6260))
        self.assertEqual(graph["other vegetables"]["whole milk"]["weight"], 222)
        self.assertEqual(graph["rolls/buns"]["whole milk"]["weight"], 209)
        self.assertEqual(graph["soda"]["whole milk"]["weight"], 174)
        self.assertEqual(len(self.analytics.item_pairs_sql(top_n=None)), 6260)

    def test_remove_mode_real(self) -> None:
        """REAL-04 Remove-duplicates mode on the real data. Expected: 38,006 records, still 14,963 baskets and 6,260 edges."""
        self.services.import_prepared(self.services.prepare_from_path(self.csv_path, "remove"))
        o = self.analytics.overview()
        self.assertEqual((o["total_observed_records"], o["total_baskets"]), (38006, 14963))
        self.assertEqual(self.algorithms.build_from_database().graph.number_of_edges(), 6260)

    def test_filtered_real(self) -> None:
        """REAL-05 Year filters partition the data. Expected: 2014 baskets + 2015 baskets = 14,963."""
        total = sum(self.analytics.overview(BasketFilter(year=y))["total_baskets"] for y in (2014, 2015))
        self.assertEqual(total, 14963)

    def test_system_equals_independent_baseline_both_modes(self) -> None:
        """REAL-06 For both duplicate modes, the system's figures equal an independent plain-Python recalculation from the CSV. Expected: every compared value equal (records, members, items, baskets, sizes, dates, nodes, edges, top-5 items and pairs, lift, matrix shape)."""
        from tools.generate_evidence import baseline_rows

        for mode in ("preserve", "remove"):
            with self.subTest(mode=mode):
                prepared = self.services.prepare_from_path(self.csv_path, mode)
                self.services.import_prepared(prepared, make_backup=False)
                o = self.analytics.overview()
                graph = self.algorithms.build_from_database().graph
                popularity = self.analytics.item_popularity(top_n=5)
                pairs = self.algorithms.top_pairs(graph, 5)
                lift = self.algorithms.pair_metrics(graph, "whole milk", "other vegetables")["lift"]
                matrix = self.algorithms.binary_matrix()
                report = prepared.result.report
                system = {
                    "observed_records": o["total_observed_records"],
                    "rejected_records": report["rejected_records"],
                    "unique_members": o["unique_members"],
                    "unique_items": o["unique_items"],
                    "total_baskets": o["total_baskets"],
                    "exact_duplicate_records": report["exact_duplicate_records"],
                    "basket_item_rows": o["basket_item_rows"],
                    "records_name_standardised": report["records_name_standardised"],
                    "average_basket_size": round(float(o["average_basket_size"]), 4),
                    "min_basket_size": o["min_basket_size"],
                    "max_basket_size": o["max_basket_size"],
                    "date_min": o["first_date"],
                    "date_max": o["last_date"],
                    "graph_nodes": graph.number_of_nodes(),
                    "graph_edges": graph.number_of_edges(),
                    "top_items": [f"{r.item_name} = {r.purchase_records}" for r in popularity.itertuples()],
                    "top_pairs": [
                        f"{r.item_a} + {r.item_b} = {r.cooccurrence_baskets}" for r in pairs.itertuples()
                    ],
                    "lift_whole_milk_other_vegetables": lift,
                    "matrix_shape": f"{matrix.shape[0]}x{matrix.shape[1]}",
                }
                rows = baseline_rows(compute_baseline(self.csv_path, mode), system)
                different = [row for row in rows if row["result"] != "MATCH"]
                self.assertEqual(different, [])
                self.assertEqual(len(rows), 27)

    def test_binary_matrix_real(self) -> None:
        """REAL-07 The AI-ready matrix is correct: 14963 x 167, only 0/1, row sums = distinct items per basket, columns = items, CSV round-trip identical. Expected: all checks true."""
        matrix = self.algorithms.binary_matrix()
        self.assertEqual(matrix.shape, (14963, 167))
        self.assertEqual(set(pd.unique(matrix.values.ravel())), {0, 1})
        per_basket = self.repo.search_baskets().set_index("basket_id")["distinct_items"]
        self.assertTrue((matrix.sum(axis=1).sort_index() == per_basket.sort_index()).all())
        self.assertEqual(list(matrix.columns), sorted(self.repo.list_item_names(purchased_only=True)))
        path = self.services.exporter.export_dataframe(matrix, "matrix_test", index=True)
        reloaded = pd.read_csv(path, index_col="basket_id")
        self.assertTrue((reloaded.values == matrix.values).all())
        self.assertEqual(list(reloaded.index), list(matrix.index))

    def test_filtered_export_matches_filter(self) -> None:
        """REAL-08 A filtered CSV export contains exactly the rows that match the filter. Expected: same row count and basket IDs as a direct parameterised SQL query; every row satisfies member/year."""
        flt = BasketFilter(member_id=1808, year=2015).validated()
        records = self.repo.search_records(flt)
        path = self.services.exporter.export_dataframe(records, "filtered_test")
        exported = pd.read_csv(path)
        expected = self.db.query_dataframe(
            "SELECT bi.transaction_id FROM basket_items bi JOIN transactions t ON t.transaction_id = bi.transaction_id "
            "WHERE t.member_id = ? AND substr(t.transaction_date, 1, 4) = ?;",
            (1808, "2015"),
        )
        self.assertGreater(len(exported), 0)
        self.assertEqual(len(exported), len(expected))
        self.assertEqual(sorted(exported.basket_id), sorted(expected.transaction_id))
        self.assertTrue((exported.member_id == 1808).all())
        self.assertTrue(exported.transaction_date.str.startswith("2015").all())


if __name__ == "__main__":
    unittest.main()
