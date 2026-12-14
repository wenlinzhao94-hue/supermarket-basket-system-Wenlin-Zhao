"""Regression tests: the recommendation network must show exactly the recommendation table.

Before the fix, the network always showed the K neighbours with the highest
co-occurrence count, even when the table was ranked by lift or confidence or
used a minimum co-occurrence, so table and chart could list different items.
"""

from __future__ import annotations

import unittest

import networkx as nx
import pandas as pd

from src.algorithm_service import SORT_OPTIONS, AlgorithmService, UnknownItemError
from tests.helpers import REAL_CSV, TempSystemTestCase


class RecommendationNetworkRealDataTests(TempSystemTestCase):
    csv_text = REAL_CSV.read_text(encoding="utf-8")

    def setUp(self) -> None:
        super().setUp()
        self.graph = self.algorithms.build_from_database().graph

    def test_network_equals_table_for_every_setting(self) -> None:
        """ALG-17 For all three ranking metrics, several minimum co-occurrences and K values, the network nodes and edge weights equal the table rows. Expected: node set = selected + related items; each edge weight = cooccurrence_count; every edge touches the selected item."""
        for item in ("whole milk", "yogurt", "sausage"):
            for sort_by in SORT_OPTIONS:
                for minimum in (1, 5, 20, 60):
                    for top_k in (1, 5, 10, 30):
                        with self.subTest(item=item, sort_by=sort_by, min=minimum, k=top_k):
                            table = self.algorithms.recommend(self.graph, item, top_k, sort_by, minimum).table
                            star = self.algorithms.recommendation_subgraph(self.graph, item, table)
                            if table.empty:
                                self.assertEqual(star.number_of_nodes(), 0)
                                continue
                            self.assertEqual(set(star.nodes), {item, *table.related_item})
                            self.assertEqual(star.number_of_edges(), len(table))
                            for row in table.itertuples():
                                self.assertEqual(
                                    star[item][row.related_item]["weight"], row.cooccurrence_count
                                )
                                self.assertGreaterEqual(row.cooccurrence_count, minimum)
                            self.assertTrue(all(item in edge for edge in star.edges))

    def test_lift_network_differs_from_old_star(self) -> None:
        """ALG-18 With lift ranking and a minimum of 20, the items shown are the table's items, not simply the strongest co-occurrence neighbours (the old behaviour). Expected: network = table items; the old ego star had a different item set."""
        table = self.algorithms.recommend(self.graph, "whole milk", 10, "lift", 20).table
        star = self.algorithms.recommendation_subgraph(self.graph, "whole milk", table)
        old = self.algorithms.ego_subgraph(self.graph, "whole milk", 10)
        self.assertEqual(set(star.nodes) - {"whole milk"}, set(table.related_item))
        self.assertNotEqual(set(star.nodes), set(old.nodes))

    def test_whole_milk_other_vegetables_lift_below_one(self) -> None:
        """ALG-19 The most frequent pair can still have lift < 1. Expected: co-occurrence 222, lift about 0.769, computed from counts (support = 222/N, confidence = 222/count(whole milk))."""
        metrics = self.algorithms.pair_metrics(self.graph, "whole milk", "other vegetables")
        n = self.graph.graph["total_baskets"]
        milk = self.graph.nodes["whole milk"]["basket_count"]
        veg = self.graph.nodes["other vegetables"]["basket_count"]
        self.assertEqual(metrics["cooccurrence_count"], 222)
        self.assertAlmostEqual(metrics["support"], 222 / n)
        self.assertAlmostEqual(metrics["confidence"], 222 / milk)
        self.assertAlmostEqual(metrics["lift"], (222 / milk) / (veg / n))
        self.assertLess(metrics["lift"], 1)
        self.assertAlmostEqual(metrics["lift"], 0.769, places=3)


class GraphEdgeCaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.algorithms = AlgorithmService.__new__(AlgorithmService)
        self.algorithms.logger = None

    def test_empty_graph(self) -> None:
        """ALG-20 Empty graph: recommendation, pairs, metrics and subgraphs return empty results without errors. Expected: empty tables and graphs, message 'no baskets'."""
        graph, operations = AlgorithmService.build_graph({})
        self.assertEqual((graph.number_of_nodes(), operations), (0, 0))
        result = self.algorithms.recommend(graph, "milk")
        self.assertTrue(result.table.empty)
        self.assertIn("no baskets", result.message)
        self.assertTrue(AlgorithmService.top_pairs(graph, 5).empty)
        self.assertEqual(AlgorithmService.strongest_subgraph(graph, 5).number_of_nodes(), 0)
        self.assertEqual(
            AlgorithmService.recommendation_subgraph(graph, "milk", result.table).number_of_nodes(), 0
        )
        self.assertEqual(AlgorithmService.pair_metrics(graph, "milk", "bread")["cooccurrence_count"], 0)

    def test_isolated_node_and_missing_pair(self) -> None:
        """ALG-21 An item bought alone has no neighbours; a missing pair gives zero metrics; an unknown item raises UnknownItemError. Expected: empty table with an explanation, no KeyError."""
        graph, _ = AlgorithmService.build_graph({"B1": {"milk", "bread"}, "B2": {"water"}})
        self.assertEqual(graph.degree("water"), 0)
        result = self.algorithms.recommend(graph, "water")
        self.assertTrue(result.table.empty)
        self.assertIn("never bought together", result.message)
        self.assertEqual(
            AlgorithmService.recommendation_subgraph(graph, "water", result.table).number_of_nodes(), 0
        )
        metrics = AlgorithmService.pair_metrics(graph, "milk", "water")
        self.assertEqual((metrics["cooccurrence_count"], metrics["lift"]), (0, 0.0))
        self.assertEqual(AlgorithmService.pair_metrics(graph, "milk", "unknown")["support"], 0.0)
        with self.assertRaises(UnknownItemError):
            self.algorithms.recommend(graph, "unknown")

    def test_subgraph_skips_rows_not_in_graph(self) -> None:
        """ALG-22 A table row whose item is not in the graph is skipped instead of raising KeyError. Expected: only valid rows drawn."""
        graph, _ = AlgorithmService.build_graph({"B1": {"milk", "bread"}})
        table = pd.DataFrame({"related_item": ["bread", "ghost"], "cooccurrence_count": [1, 3]})
        star = AlgorithmService.recommendation_subgraph(graph, "milk", table)
        self.assertEqual(set(star.nodes), {"milk", "bread"})
        self.assertIsInstance(star, nx.Graph)


if __name__ == "__main__":
    unittest.main()
