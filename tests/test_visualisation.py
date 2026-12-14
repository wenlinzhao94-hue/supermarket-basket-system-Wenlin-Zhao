"""Tests for VisualisationService (all six charts, empty data and PNG output)."""

from __future__ import annotations

import unittest

import pandas as pd

from src.query_filters import BasketFilter
from tests.helpers import TempSystemTestCase

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class ChartTests(TempSystemTestCase):
    def charts_for(self, flt: BasketFilter | None = None) -> dict:
        charts = self.services.charts
        graph = self.algorithms.build_from_database(flt).graph
        figures = {
            "top_items": charts.top_items_chart(self.analytics.item_popularity(flt, top_n=10)),
            "monthly": charts.monthly_activity_chart(self.analytics.monthly_activity(flt)),
            "members": charts.top_members_chart(self.analytics.member_activity(flt, top_n=10)),
            "sizes": charts.basket_size_chart(self.analytics.basket_size_distribution(flt)),
            "pairs": charts.item_pairs_chart(self.algorithms.top_pairs(graph, 10)),
        }
        if graph.has_node("milk"):
            figures["network"] = charts.network_chart(
                self.algorithms.ego_subgraph(graph, "milk", 5), focus_item="milk"
            )
        else:
            figures["network"] = charts.network_chart(graph.subgraph([]))
        return figures

    def test_six_charts_saved_as_png(self) -> None:
        """VIS-01 All six charts are generated and saved. Expected: 6 non-empty PNG files with a valid PNG signature."""
        for name, figure in self.charts_for().items():
            path = self.services.charts.save(figure, f"{name}.png")
            with self.subTest(chart=name):
                self.assertTrue(path.exists())
                self.assertEqual(path.read_bytes()[:8], PNG_SIGNATURE)

    def test_titles_and_axis_labels(self) -> None:
        """VIS-02 Charts have English titles and labelled axes. Expected: title contains 'Top 10 Most Frequently Purchased Items'; x label mentions 'Purchase records'."""
        figure = self.services.charts.top_items_chart(self.analytics.item_popularity(top_n=10))
        axes = figure.axes[0]
        self.assertIn("Top 10 Most Frequently Purchased Items", axes.get_title(loc="left"))
        self.assertIn("Purchase records", axes.get_xlabel())
        labels = [label.get_text() for label in axes.get_yticklabels()]
        self.assertEqual(labels[-1], "milk")  # largest bar drawn at the top
        self.services.charts.close(figure)

    def test_empty_data_does_not_crash(self) -> None:
        """VIS-03 Empty results produce a 'No data' chart instead of an error. Expected: 6 figures saved for a filter with no baskets."""
        for name, figure in self.charts_for(BasketFilter(member_id=999)).items():
            with self.subTest(chart=name):
                text = " ".join(t.get_text() for t in figure.axes[0].texts)
                self.assertIn("No data", text)
                self.services.charts.save(figure, f"empty_{name}.png")
        empty = self.services.charts.top_items_chart(pd.DataFrame(columns=["item_name", "purchase_records"]))
        self.services.charts.close(empty)

    def test_high_resolution_output(self) -> None:
        """VIS-04 Charts can be exported at 300 DPI. Expected: a 10-inch-wide chart is at least 2,500 pixels wide (the tight bounding box trims some margin)."""
        figure = self.services.charts.basket_size_chart(self.analytics.basket_size_distribution())
        data = self.services.charts.to_png_bytes(figure, dpi=300)
        self.services.charts.close(figure)
        width = int.from_bytes(data[16:20], "big")  # PNG IHDR width field
        self.assertGreaterEqual(width, 2500)

    def test_small_networks(self) -> None:
        """VIS-05 Regression: networks with 1 or 2 nodes on one line render at 200 DPI. Expected: PNG bytes produced (earlier version raised 'raster overflow')."""
        graph = self.algorithms.build_from_database().graph
        for top_k in (1, 2):
            subgraph = self.algorithms.ego_subgraph(graph, "bread", top_k)
            figure = self.services.charts.network_chart(subgraph, focus_item="bread")
            with self.subTest(nodes=subgraph.number_of_nodes()):
                self.assertEqual(self.services.charts.to_png_bytes(figure, dpi=200)[:8], PNG_SIGNATURE)
            self.services.charts.close(figure)
        single = graph.subgraph(["butter"]).copy()
        figure = self.services.charts.network_chart(single, focus_item="butter")
        self.assertEqual(self.services.charts.to_png_bytes(figure, dpi=200)[:8], PNG_SIGNATURE)
        self.services.charts.close(figure)


if __name__ == "__main__":
    unittest.main()
