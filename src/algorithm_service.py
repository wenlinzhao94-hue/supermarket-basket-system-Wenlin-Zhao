"""Option A: weighted, undirected item co-occurrence graph and recommendations.

Graph representation
--------------------
* node        : one item. Node attribute ``basket_count`` = number of baskets
                in scope that contain the item.
* edge (A, B) : A and B appear together in at least one basket.
* edge weight : number of *different* baskets containing both A and B.
* graph attribute ``total_baskets`` = N, the number of baskets in scope.

The graph is stored in a ``networkx.Graph`` (an adjacency dictionary:
node -> neighbour -> edge attributes). Construction, neighbour look-up,
metric calculation and ranking are written out explicitly below; no
ready-made NetworkX recommendation function is used.

Complexity (N baskets, k_i distinct items in basket i, V items, E edges,
d neighbours of the selected item, R = sum of k_i basket-item rows)
-------------------------------------------------------------------
* SQL read of basket-item rows           : O(R log R) for the ORDER BY
* grouping rows into sets                : O(R) time, O(R) space
* sorting each basket's items            : O(sum k_i log k_i)
* generating and counting pairs          : O(sum k_i^2) time
* graph storage                          : O(V + E) space
* recommendation for one item            : O(d) metrics + O(d log d) sort
"""

from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass, field
from itertools import combinations
from typing import Iterable, Mapping

import networkx as nx
import pandas as pd

from src.activity_logger import ActivityLogger
from src.database_manager import DatabaseManager
from src.query_filters import BasketFilter
from src.validators import ValidationError, normalise_item_name, validate_positive_int

SORT_OPTIONS = {
    "cooccurrence": "Co-occurrence count",
    "confidence": "Confidence",
    "lift": "Lift",
}

RECOMMENDATION_COLUMNS = [
    "rank",
    "selected_item",
    "related_item",
    "cooccurrence_count",
    "support",
    "confidence",
    "lift",
]


class UnknownItemError(ValidationError):
    """The requested item is not a node in the current graph."""


@dataclass
class GraphBuildResult:
    """The graph plus measurements taken while building it."""

    graph: nx.Graph
    total_baskets: int
    basket_item_rows: int
    pair_operations: int
    load_seconds: float
    build_seconds: float

    @property
    def node_count(self) -> int:
        return self.graph.number_of_nodes()

    @property
    def edge_count(self) -> int:
        return self.graph.number_of_edges()


@dataclass
class RecommendationResult:
    """Ranked related items for one selected item."""

    selected_item: str
    table: pd.DataFrame
    neighbour_count: int
    seconds: float
    message: str = ""
    settings: dict[str, object] = field(default_factory=dict)


class AlgorithmService:
    """Build the co-occurrence graph and answer related-item queries."""

    def __init__(self, database: DatabaseManager, logger: ActivityLogger | None = None) -> None:
        self.db = database
        self.logger = logger

    # ======================================================== data loading
    def load_baskets(self, basket_filter: BasketFilter | None = None) -> tuple[dict[str, set[str]], int]:
        """Read the baskets in scope and return ``{basket_id: {item, ...}}``.

        Returns the mapping and the number of basket-item rows read. Items are
        stored in a ``set`` so an item counted several times in a basket
        (observed_count > 1) is still only one member of the set.
        """
        flt = (basket_filter or BasketFilter()).validated()
        scope_sql, params = flt.scope_cte()
        rows = self.db.fetch_all(
            scope_sql + """
            SELECT bi.transaction_id, i.item_name
            FROM scope AS s
            JOIN basket_items AS bi ON bi.transaction_id = s.transaction_id
            JOIN items AS i         ON i.item_id = bi.item_id
            ORDER BY bi.transaction_id, i.item_name;
            """,
            params,
        )
        baskets: dict[str, set[str]] = defaultdict(set)
        for row in rows:
            baskets[row["transaction_id"]].add(row["item_name"])
        return dict(baskets), len(rows)

    # =================================================== graph construction
    @staticmethod
    def build_graph(baskets: Mapping[str, Iterable[str]]) -> tuple[nx.Graph, int]:
        """Build the weighted, undirected co-occurrence graph.

        Steps for every basket:
          1. turn its items into a set (duplicates inside a basket disappear);
          2. add/update one node per item (``basket_count`` += 1);
          3. create every unordered pair with ``itertools.combinations`` on the
             sorted items, so (A, B) and (B, A) are the same pair and an item
             is never paired with itself;
          4. add the edge with weight 1, or add 1 to the existing weight.

        Empty baskets are skipped. Items that never share a basket remain as
        isolated nodes. Returns the graph and the number of pair operations
        performed (= sum of k_i * (k_i - 1) / 2).
        """
        graph = nx.Graph()
        total_baskets = 0
        pair_operations = 0
        for items in baskets.values():
            unique_items = sorted({str(item) for item in items})
            if not unique_items:
                continue
            total_baskets += 1
            for item in unique_items:
                if graph.has_node(item):
                    graph.nodes[item]["basket_count"] += 1
                else:
                    graph.add_node(item, basket_count=1)
            for item_a, item_b in combinations(unique_items, 2):
                pair_operations += 1
                if graph.has_edge(item_a, item_b):
                    graph[item_a][item_b]["weight"] += 1
                else:
                    graph.add_edge(item_a, item_b, weight=1)
        graph.graph["total_baskets"] = total_baskets
        return graph, pair_operations

    def build_from_database(self, basket_filter: BasketFilter | None = None) -> GraphBuildResult:
        """Load the scoped baskets from SQLite and build the graph, timing both steps."""
        start = time.perf_counter()
        baskets, row_count = self.load_baskets(basket_filter)
        loaded = time.perf_counter()
        graph, pair_operations = self.build_graph(baskets)
        built = time.perf_counter()
        result = GraphBuildResult(
            graph=graph,
            total_baskets=graph.graph["total_baskets"],
            basket_item_rows=row_count,
            pair_operations=pair_operations,
            load_seconds=loaded - start,
            build_seconds=built - loaded,
        )
        if self.logger:
            self.logger.log_action(
                "ALGORITHM",
                f"Graph built: nodes={result.node_count} edges={result.edge_count} "
                f"baskets={result.total_baskets} load={result.load_seconds:.4f}s "
                f"build={result.build_seconds:.4f}s",
            )
        return result

    # ======================================================= graph queries
    @staticmethod
    def graph_summary(graph: nx.Graph) -> dict[str, object]:
        """Size and shape of the graph."""
        nodes = graph.number_of_nodes()
        degrees = [degree for _, degree in graph.degree()]
        return {
            "nodes": nodes,
            "edges": graph.number_of_edges(),
            "isolated_nodes": sum(1 for degree in degrees if degree == 0),
            "density": round(nx.density(graph), 4) if nodes > 1 else 0.0,
            "average_degree": round(sum(degrees) / nodes, 2) if nodes else 0.0,
            "total_baskets": graph.graph.get("total_baskets", 0),
            "total_edge_weight": int(sum(w for _, _, w in graph.edges(data="weight"))),
        }

    @staticmethod
    def top_pairs(graph: nx.Graph, top_n: int = 10) -> pd.DataFrame:
        """Most frequent item pairs (heaviest edges), ties broken by item names."""
        top_n = validate_positive_int(top_n, "Number of pairs", 100000)
        total = graph.graph.get("total_baskets", 0)
        edges = []
        for item_a, item_b, weight in graph.edges(data="weight"):
            first, second = sorted((item_a, item_b))
            edges.append((first, second, int(weight)))
        edges.sort(key=lambda edge: (-edge[2], edge[0], edge[1]))
        rows = [
            {
                "item_a": first,
                "item_b": second,
                "cooccurrence_baskets": weight,
                "basket_percentage": round(100.0 * weight / total, 3) if total else 0.0,
            }
            for first, second, weight in edges[:top_n]
        ]
        return pd.DataFrame(rows, columns=["item_a", "item_b", "cooccurrence_baskets", "basket_percentage"])

    @staticmethod
    def pair_metrics(graph: nx.Graph, item_a: str, item_b: str) -> dict[str, float]:
        """Support, confidence (A -> B) and lift for one pair of items.

        support(A, B)       = baskets with A and B / N
        confidence(A -> B)  = baskets with A and B / baskets with A
        lift(A -> B)        = confidence(A -> B) / (baskets with B / N)
        Every division checks for zero first.
        """
        total = graph.graph.get("total_baskets", 0)
        together = graph[item_a][item_b]["weight"] if graph.has_edge(item_a, item_b) else 0
        count_a = graph.nodes[item_a]["basket_count"] if graph.has_node(item_a) else 0
        count_b = graph.nodes[item_b]["basket_count"] if graph.has_node(item_b) else 0
        support = together / total if total else 0.0
        confidence = together / count_a if count_a else 0.0
        share_b = count_b / total if total else 0.0
        lift = confidence / share_b if share_b else 0.0
        return {"cooccurrence_count": together, "support": support, "confidence": confidence, "lift": lift}

    def recommend(
        self,
        graph: nx.Graph,
        item_name: str,
        top_k: int = 10,
        sort_by: str = "cooccurrence",
        min_cooccurrence: int = 1,
    ) -> RecommendationResult:
        """Return the Top-K related items for ``item_name``.

        1. find the node; 2. read its neighbours from the adjacency dict;
        3. compute support/confidence/lift for each neighbour; 4. drop
        neighbours below ``min_cooccurrence``; 5. sort by the chosen metric
        (ties: co-occurrence count, then item name); 6. keep the first K.
        """
        start = time.perf_counter()
        top_k = validate_positive_int(top_k, "Top-K", 1000)
        min_cooccurrence = validate_positive_int(min_cooccurrence, "Minimum co-occurrence")
        if sort_by not in SORT_OPTIONS:
            raise ValidationError(f"Unknown sort option '{sort_by}'. Use one of {list(SORT_OPTIONS)}.")
        settings = {"top_k": top_k, "sort_by": sort_by, "min_cooccurrence": min_cooccurrence}

        if graph.number_of_nodes() == 0 or graph.graph.get("total_baskets", 0) == 0:
            return RecommendationResult(
                str(item_name),
                pd.DataFrame(columns=RECOMMENDATION_COLUMNS),
                0,
                time.perf_counter() - start,
                "There are no baskets in the current scope.",
                settings,
            )
        item = normalise_item_name(item_name)
        if not graph.has_node(item):
            raise UnknownItemError(f"Item '{item}' does not appear in any basket in the current scope.")

        neighbours = graph[item]  # adjacency view: neighbour -> {"weight": w}
        candidates = []
        for related_item in neighbours:
            metrics = self.pair_metrics(graph, item, related_item)
            if metrics["cooccurrence_count"] >= min_cooccurrence:
                candidates.append((related_item, metrics))

        primary = {
            "cooccurrence": lambda m: m["cooccurrence_count"],
            "confidence": lambda m: m["confidence"],
            "lift": lambda m: m["lift"],
        }[sort_by]
        # Full sort of the d candidates: O(d log d).
        candidates.sort(key=lambda pair: (-primary(pair[1]), -pair[1]["cooccurrence_count"], pair[0]))

        rows = [
            {
                "rank": position,
                "selected_item": item,
                "related_item": related_item,
                "cooccurrence_count": int(metrics["cooccurrence_count"]),
                "support": round(metrics["support"], 6),
                "confidence": round(metrics["confidence"], 6),
                "lift": round(metrics["lift"], 6),
            }
            for position, (related_item, metrics) in enumerate(candidates[:top_k], start=1)
        ]
        table = pd.DataFrame(rows, columns=RECOMMENDATION_COLUMNS)
        if not neighbours:
            message = f"'{item}' was never bought together with another item in the current scope."
        elif table.empty:
            message = f"No related item reaches the minimum co-occurrence of {min_cooccurrence}."
        elif len(candidates) < top_k:
            message = f"Only {len(candidates)} related item(s) are available."
        else:
            message = ""
        elapsed = time.perf_counter() - start
        if self.logger:
            self.logger.log_action(
                "ALGORITHM",
                f"Recommendation for '{item}': k={top_k} sort={sort_by} min={min_cooccurrence} "
                f"neighbours={len(neighbours)} returned={len(table)} time={elapsed:.6f}s",
            )
        return RecommendationResult(item, table, len(neighbours), elapsed, message, settings)

    # ===================================================== visual subgraphs
    @staticmethod
    def ego_subgraph(
        graph: nx.Graph, item_name: str, top_k: int = 10, include_neighbour_edges: bool = False
    ) -> nx.Graph:
        """The selected item and its K strongest neighbours, for plotting.

        By default only the K edges from the selected item are kept (a star).
        Neighbours are chosen by co-occurrence count only; to draw the items of
        a recommendation table (any ranking metric or minimum) the interface
        uses ``recommendation_subgraph`` instead.
        """
        item = normalise_item_name(item_name)
        if not graph.has_node(item):
            raise UnknownItemError(f"Item '{item}' is not in the graph.")
        neighbours = sorted(graph[item].items(), key=lambda pair: (-pair[1]["weight"], pair[0]))[:top_k]
        if include_neighbour_edges:
            return graph.subgraph([item] + [name for name, _ in neighbours]).copy()
        star = nx.Graph()
        star.graph.update(graph.graph)
        star.add_node(item, **graph.nodes[item])
        for name, data in neighbours:
            star.add_node(name, **graph.nodes[name])
            star.add_edge(item, name, weight=data["weight"])
        return star

    @staticmethod
    def recommendation_subgraph(graph: nx.Graph, selected_item: str, table: pd.DataFrame) -> nx.Graph:
        """A star built from exactly the rows of a recommendation table.

        The nodes are the selected item and every ``related_item`` in ``table``,
        in the same order, so the network always shows the same items as the
        table (whatever ranking metric, Top-K and minimum co-occurrence were
        used). The edge weight is the row's ``cooccurrence_count`` - edges show
        co-occurrence even when the items were ranked by confidence or lift.
        Rows whose related item is not in ``graph`` are skipped (the table must
        come from the same graph). An empty table gives an empty graph.
        """
        star = nx.Graph()
        star.graph.update(graph.graph)
        if table is None or table.empty:
            return star
        item = normalise_item_name(selected_item)
        if not graph.has_node(item):
            raise UnknownItemError(f"Item '{item}' is not in the graph.")
        star.add_node(item, **graph.nodes[item])
        for row in table.itertuples(index=False):
            related = row.related_item
            if not graph.has_node(related) or not graph.has_edge(item, related):
                continue
            star.add_node(related, **graph.nodes[related])
            star.add_edge(item, related, weight=int(row.cooccurrence_count))
        return star

    @staticmethod
    def strongest_subgraph(graph: nx.Graph, max_edges: int = 25) -> nx.Graph:
        """Subgraph made of the heaviest ``max_edges`` edges (for an overview plot)."""
        edges = sorted(graph.edges(data="weight"), key=lambda edge: (-edge[2], *sorted((edge[0], edge[1]))))[
            :max_edges
        ]
        subgraph = nx.Graph()
        subgraph.graph.update(graph.graph)
        for item_a, item_b, weight in edges:
            for node in (item_a, item_b):
                subgraph.add_node(node, **graph.nodes[node])
            subgraph.add_edge(item_a, item_b, weight=weight)
        return subgraph

    # ===================================================== AI-ready output
    def binary_matrix(self, basket_filter: BasketFilter | None = None) -> pd.DataFrame:
        """Basket x item matrix: 1 if the basket contains the item, otherwise 0.

        ``basket_id`` is the index (an identifier, not a feature). Columns are
        item names in alphabetical order. Values are 0/1 integers.
        """
        baskets, _ = self.load_baskets(basket_filter)
        items = sorted({item for basket in baskets.values() for item in basket})
        basket_ids = sorted(baskets)
        position = {item: index for index, item in enumerate(items)}
        matrix = [[0] * len(items) for _ in basket_ids]
        for row_index, basket_id in enumerate(basket_ids):
            for item in baskets[basket_id]:
                matrix[row_index][position[item]] = 1
        frame = pd.DataFrame(
            matrix, index=pd.Index(basket_ids, name="basket_id"), columns=items, dtype="int8"
        )
        if self.logger:
            self.logger.log_action(
                "ALGORITHM", f"Binary matrix built: {frame.shape[0]} baskets x {frame.shape[1]} items."
            )
        return frame

    # ========================================================== benchmark
    def benchmark(
        self, fractions: Iterable[float] = (0.25, 0.5, 0.75, 1.0), repeats: int = 3
    ) -> pd.DataFrame:
        """Measure graph-building time on growing shares of the stored baskets.

        Baskets are taken in basket-ID order (deterministic). The best of
        ``repeats`` runs is reported to reduce noise. The ``pair_operations``
        column is the sum of k_i(k_i - 1)/2, the term that dominates O(sum k_i^2).
        """
        baskets, _ = self.load_baskets()
        ordered = sorted(baskets.items())
        rows = []
        for fraction in fractions:
            subset = dict(ordered[: max(1, int(len(ordered) * fraction))]) if ordered else {}
            timings = []
            pair_operations = 0
            graph = nx.Graph()
            for _ in range(max(1, repeats)):
                start = time.perf_counter()
                graph, pair_operations = self.build_graph(subset)
                timings.append(time.perf_counter() - start)
            sum_k_squared = sum(len(items) ** 2 for items in subset.values())
            rows.append(
                {
                    "basket_fraction": fraction,
                    "baskets": len(subset),
                    "sum_k_squared": sum_k_squared,
                    "pair_operations": pair_operations,
                    "nodes": graph.number_of_nodes(),
                    "edges": graph.number_of_edges(),
                    "best_build_seconds": round(min(timings), 6),
                    "microseconds_per_pair": (
                        round(1e6 * min(timings) / pair_operations, 4) if pair_operations else 0.0
                    ),
                }
            )
        if self.logger:
            self.logger.log_action("ALGORITHM", f"Benchmark run on {len(rows)} data sizes.")
        return pd.DataFrame(rows)
