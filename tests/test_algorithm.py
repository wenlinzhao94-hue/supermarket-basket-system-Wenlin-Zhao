"""Tests for AlgorithmService (co-occurrence graph and recommendations)."""

from __future__ import annotations

import unittest

from src.algorithm_service import AlgorithmService, UnknownItemError
from src.query_filters import BasketFilter
from src.validators import ValidationError
from tests.helpers import TempSystemTestCase

# Data given in the coursework specification for algorithm testing.
SPEC_BASKETS = {
    "basket_1": ["milk", "bread", "bread"],
    "basket_2": ["milk", "eggs"],
    "basket_3": ["milk", "bread"],
}


class GraphConstructionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.service = AlgorithmService(database=None)  # pure algorithm tests need no database
        self.graph, self.pair_operations = self.service.build_graph(SPEC_BASKETS)

    def test_edge_weights(self) -> None:
        """ALG-01 Edge weights count baskets. Expected: milk-bread = 2, milk-eggs = 1, 3 nodes, 2 edges, N = 3."""
        self.assertEqual(self.graph["milk"]["bread"]["weight"], 2)
        self.assertEqual(self.graph["milk"]["eggs"]["weight"], 1)
        self.assertEqual((self.graph.number_of_nodes(), self.graph.number_of_edges()), (3, 2))
        self.assertEqual(self.graph.graph["total_baskets"], 3)

    def test_duplicate_item_in_basket_counted_once(self) -> None:
        """ALG-02 'bread' twice in basket 1 adds only 1 to the edge and to its basket count. Expected: bread basket_count = 2, pair operations = 3."""
        self.assertEqual(self.graph.nodes["bread"]["basket_count"], 2)
        self.assertEqual(self.pair_operations, 3)

    def test_no_self_loops_and_undirected(self) -> None:
        """ALG-03 No item is linked to itself and (A,B) equals (B,A). Expected: no bread-bread edge; graph['bread']['milk'] is the same edge."""
        self.assertFalse(self.graph.has_edge("bread", "bread"))
        self.assertEqual(self.graph["bread"]["milk"]["weight"], self.graph["milk"]["bread"]["weight"])

    def test_top1_and_metrics(self) -> None:
        """ALG-04 Recommendation for milk. Expected: Top-1 = bread; support 2/3, confidence 2/3, lift 1."""
        result = self.service.recommend(self.graph, "milk", top_k=1)
        row = result.table.iloc[0]
        self.assertEqual(row["related_item"], "bread")
        self.assertAlmostEqual(row["support"], 2 / 3, places=6)
        self.assertAlmostEqual(row["confidence"], 2 / 3, places=6)
        self.assertAlmostEqual(row["lift"], 1.0, places=6)

    def test_reverse_confidence(self) -> None:
        """ALG-05 Confidence is directional. Expected: confidence(bread -> milk) = 1 and lift = 1."""
        metrics = self.service.pair_metrics(self.graph, "bread", "milk")
        self.assertAlmostEqual(metrics["confidence"], 1.0)
        self.assertAlmostEqual(metrics["lift"], 1.0)

    def test_isolated_node(self) -> None:
        """ALG-06 An item bought only alone is an isolated node. Expected: 'tea' node with degree 0 and an explanatory empty result."""
        graph, _ = self.service.build_graph({**SPEC_BASKETS, "basket_4": ["tea"]})
        self.assertTrue(graph.has_node("tea"))
        self.assertEqual(graph.degree("tea"), 0)
        result = self.service.recommend(graph, "tea")
        self.assertTrue(result.table.empty)
        self.assertIn("never bought together", result.message)
        self.assertEqual(self.service.graph_summary(graph)["isolated_nodes"], 1)

    def test_unknown_item(self) -> None:
        """ALG-07 An unknown item is reported clearly. Expected: UnknownItemError."""
        with self.assertRaises(UnknownItemError):
            self.service.recommend(self.graph, "caviar")

    def test_empty_baskets(self) -> None:
        """ALG-08 No baskets (or only empty ones). Expected: empty graph, N = 0, empty recommendation with a message."""
        graph, _ = self.service.build_graph({"b1": [], "b2": []})
        self.assertEqual(graph.number_of_nodes(), 0)
        self.assertEqual(graph.graph["total_baskets"], 0)
        result = self.service.recommend(graph, "milk")
        self.assertTrue(result.table.empty)
        self.assertIn("no baskets", result.message.lower())

    def test_top_k_larger_than_neighbours(self) -> None:
        """ALG-09 Top-K larger than the neighbour count. Expected: 2 rows for milk and an 'Only 2' message."""
        result = self.service.recommend(self.graph, "milk", top_k=10)
        self.assertEqual(len(result.table), 2)
        self.assertIn("Only 2", result.message)

    def test_sorting_options_and_minimum(self) -> None:
        """ALG-10 Sorting by lift and the minimum co-occurrence. Expected: lift ties are broken by count; a->b lift 2 ranks before a->c; min 2 keeps only bread."""
        # milk is in every basket, so lift(milk -> x) = 1 for every x; the tie is broken by co-occurrence count.
        by_lift = self.service.recommend(self.graph, "milk", sort_by="lift")
        self.assertEqual(list(by_lift.table["related_item"]), ["bread", "eggs"])
        self.assertTrue((by_lift.table["lift"].round(6) == 1.0).all())
        graph, _ = self.service.build_graph({"1": ["a", "b"], "2": ["a", "c"], "3": ["c"], "4": ["c"]})
        lift = self.service.recommend(graph, "a", sort_by="lift").table
        self.assertEqual(list(lift["related_item"]), ["b", "c"])
        self.assertAlmostEqual(lift.iloc[0]["lift"], 2.0)
        minimum = self.service.recommend(self.graph, "milk", min_cooccurrence=2)
        self.assertEqual(list(minimum.table["related_item"]), ["bread"])

    def test_invalid_parameters(self) -> None:
        """ALG-11 Invalid Top-K, minimum or sort option. Expected: ValidationError for k = 0, min = 0 and sort 'price'."""
        for kwargs in ({"top_k": 0}, {"min_cooccurrence": 0}, {"sort_by": "price"}):
            with self.assertRaises(ValidationError):
                self.service.recommend(self.graph, "milk", **kwargs)

    def test_top_pairs_and_subgraphs(self) -> None:
        """ALG-12 Top pairs and subgraphs for plotting. Expected: (bread, milk) first; ego graph of milk with k=1 has 2 nodes."""
        pairs = self.service.top_pairs(self.graph, 5)
        self.assertEqual((pairs.iloc[0]["item_a"], pairs.iloc[0]["item_b"]), ("bread", "milk"))
        self.assertEqual(self.service.ego_subgraph(self.graph, "milk", 1).number_of_nodes(), 2)
        self.assertEqual(self.service.strongest_subgraph(self.graph, 1).number_of_edges(), 1)


class GraphFromDatabaseTests(TempSystemTestCase):
    def test_graph_matches_sql_cross_check(self) -> None:
        """ALG-13 Graph edges equal the independent SQL self-join. Expected: same 4 pairs with identical weights."""
        graph = self.algorithms.build_from_database().graph
        sql_pairs = self.analytics.item_pairs_sql(top_n=None)
        graph_pairs = self.algorithms.top_pairs(graph, 100)
        self.assertEqual(
            sorted(zip(sql_pairs["item_a"], sql_pairs["item_b"], sql_pairs["cooccurrence_baskets"])),
            sorted(zip(graph_pairs["item_a"], graph_pairs["item_b"], graph_pairs["cooccurrence_baskets"])),
        )

    def test_observed_count_does_not_inflate_edges(self) -> None:
        """ALG-14 observed_count = 2 for bread does not double the bread-milk edge. Expected: weight 2 (two baskets)."""
        graph = self.algorithms.build_from_database().graph
        self.assertEqual(graph["bread"]["milk"]["weight"], 2)

    def test_graph_follows_filter_and_crud(self) -> None:
        """ALG-15 The graph uses the filter scope and reflects CRUD changes. Expected: 2014 scope has 1 isolated node; after a new basket bread-eggs edge appears."""
        filtered = self.algorithms.build_from_database(BasketFilter(year=2014)).graph
        self.assertEqual((filtered.number_of_nodes(), filtered.number_of_edges()), (1, 0))
        self.assertFalse(self.algorithms.build_from_database().graph.has_edge("bread", "eggs"))
        basket = self.repo.create_basket(3, "2015-03-01", "bread")
        self.repo.add_item_to_basket(basket, "eggs")
        self.assertEqual(self.algorithms.build_from_database().graph["bread"]["eggs"]["weight"], 1)

    def test_benchmark_runs(self) -> None:
        """ALG-16 The timing benchmark returns one row per data size. Expected: 4 rows; pair operations never decrease."""
        bench = self.algorithms.benchmark(repeats=1)
        self.assertEqual(len(bench), 4)
        self.assertTrue(bench["pair_operations"].is_monotonic_increasing)


if __name__ == "__main__":
    unittest.main()
