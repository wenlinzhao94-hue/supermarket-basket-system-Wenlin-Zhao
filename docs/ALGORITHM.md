# Advanced Data Structure and Algorithm – Option A: Item Co-occurrence Graph

Implementation: `src/algorithm_service.py` (`AlgorithmService`). Tests: `tests/test_algorithm.py`
(ALG-01 … ALG-16), `tests/test_recommendation_network.py` (ALG-17 … ALG-22) and
`tests/test_integration.py` (REAL-03, REAL-06, REAL-07).

## 1. Graph representation

| Element | Meaning | Stored as |
|---|---|---|
| Node | One item | `graph.nodes[item]` with attribute `basket_count` = baskets in scope containing the item |
| Edge (A, B) | A and B were in at least one common basket | undirected edge in `networkx.Graph` |
| Edge weight | Number of **different** baskets containing both A and B | `graph[A][B]["weight"]` |
| Graph attribute | N = number of non-empty baskets in scope | `graph.graph["total_baskets"]` |

`networkx.Graph` stores an **adjacency dictionary** (`node → {neighbour → edge data}`), so
"neighbours of A" and "weight of (A, B)" are dictionary look-ups (average O(1) per access).
NetworkX is used only as the container and for drawing layouts; construction, neighbour
traversal, metrics and ranking are written in plain Python in `AlgorithmService`.

## 2. Construction algorithm (`load_baskets` + `build_graph`)

```text
rows  ← SQL: SELECT transaction_id, item_name FROM scope JOIN basket_items JOIN items
           ORDER BY transaction_id, item_name
baskets ← defaultdict(set)                        # group by basket ID
for (basket_id, item) in rows: baskets[basket_id].add(item)   # set removes repeats

G ← empty undirected graph
for items in baskets.values():
    unique ← sorted(set(items))                   # an item counts once per basket
    if unique is empty: continue
    N ← N + 1
    for item in unique: add node or basket_count[item] += 1
    for (a, b) in itertools.combinations(unique, 2):   # each unordered pair once, no (a, a)
        if G has edge (a, b): G[a][b].weight += 1
        else: add edge (a, b) with weight 1
G.total_baskets ← N
return G
```

Correctness properties (all tested):

* `bread, bread` in one basket adds **1**, not 2, to its edges (ALG-02, ALG-14).
* `(A, B)` and `(B, A)` are the same undirected edge (ALG-03); no self-loops (ALG-03).
* Items bought only alone remain as **isolated nodes** (ALG-06).
* The 6,260 graph edges and their weights equal an independent SQL self-join (ALG-13, REAL-03).

## 3. Recommendation algorithm (`recommend`)

1. Normalise the selected item name and find its node (unknown → `UnknownItemError`).
2. Read its neighbours from the adjacency dictionary (`graph[item]`).
3. For each neighbour B, compute with the same N for every metric:
   * **support(A, B)** = w(A, B) / N
   * **confidence(A → B)** = w(A, B) / count(A)
   * **lift(A → B)** = confidence(A → B) / (count(B) / N)
   Each division is guarded against zero.
4. Drop neighbours with w(A, B) below the minimum co-occurrence (default 1; useful with lift).
5. Sort by the chosen metric (co-occurrence count by default, or confidence, or lift), ties by
   count then by item name (deterministic order).
6. Return the first K rows, with a message when there are no baskets, no neighbours, or fewer
   than K neighbours.

Worked example from the specification (ALG-04): baskets {milk, bread, bread}, {milk, eggs},
{milk, bread} → w(milk, bread) = 2, N = 3, count(milk) = 3, count(bread) = 2;
support = 2/3, confidence = 2/3, lift = (2/3)/(2/3) = 1; Top-1 for milk = bread.

The UI heading reads "Customers whose baskets contained this item also bought..." and states that
this is association from historical co-occurrence, not a trained machine-learning model, and not
evidence of causation.

### 3.1 Interpreting lift

| Lift | Meaning |
|---|---|
| lift > 1 | A and B are in the same basket **more often** than expected if they were independent: a positive association. |
| lift = 1 | Exactly as often as independence predicts: no association. |
| lift < 1 | **Less often** than independence predicts. |

On the real data the most frequent pair, whole milk + other vegetables (222 baskets), has
lift(whole milk → other vegetables) = (222 / 2,363) / (1,827 / 14,963) ≈ **0.769**, i.e. below 1.
Both items are very common on their own, so seeing them together often is expected by chance; a
high co-occurrence count does not mean a strong association (ALG-19, `evidence/baseline_verification.csv`).

All three metrics describe **association in past baskets, not causation**: buying A does not make a
customer buy B. Lift is also **unstable for rare pairs**: a pair seen in one or two baskets of rare
items can get a very high lift by chance. The *minimum co-occurrence* setting removes such pairs
before ranking (the evidence uses a minimum of 20 baskets for lift rankings).

### 3.2 Network chart for a recommendation

`recommendation_subgraph(graph, item, table)` draws **exactly the rows of the recommendation table**:
the selected item and each related item in the table, whatever ranking metric, Top-K and minimum
co-occurrence produced it (ALG-17). The edge width and label always show the **co-occurrence count**,
also when the items were ranked by confidence or lift; the chart title, a note under the chart, the
legend and a caption say so. If the table is empty, no chart is drawn and a message explains why
(UI-10). A separate, clearly labelled **global network** (`strongest_subgraph`) shows the strongest
pairs among all items and does not depend on the recommendation settings.

## 4. Complexity analysis

Symbols: N baskets in scope, kᵢ distinct items in basket i, R = Σkᵢ basket-item rows,
V item nodes, E edges, d neighbours of the selected item, K requested results.

| Step (actual code) | Time | Extra space |
|---|---|---|
| Scope CTE + join in SQLite (`basket_sizes` GROUP BY over R rows, joins via PK/indexes) | O(R log R) | O(N) temporary |
| `ORDER BY transaction_id, item_name` | O(R log R) | O(R) |
| Group rows into `defaultdict(set)` | O(R) average | O(R) |
| `sorted(set(items))` per basket | O(Σ kᵢ log kᵢ) | O(max kᵢ) |
| Node updates | O(R) | O(V) |
| Pair generation and edge updates (`combinations`) | **O(Σ kᵢ²)** (exactly Σ kᵢ(kᵢ−1)/2 updates, each O(1) average) | O(E) |
| **Graph storage** | – | **O(V + E)** |
| **Build total** | **O(R log R + Σ kᵢ²)** | **O(R + V + E)** |
| Recommendation: neighbour scan + metrics | O(d) | O(d) |
| Recommendation: full sort | **O(d log d)** | O(d) |
| Recommendation: slice Top-K | O(K) | O(K) |
| Recommendation network (`recommendation_subgraph`) | O(K) | O(K) |
| Top pairs (`top_pairs`: sort all edges) | O(E log E) | O(E) |
| Binary matrix (`load_baskets` as above, then sort basket IDs and items, allocate, fill) | O(R log R + N log N + V log V + N·V) | O(N·V) |

The Big-O rows were checked against the current code (`load_baskets`, `build_graph`, `recommend`,
`recommendation_subgraph`, `binary_matrix`). Worst case for E is V(V−1)/2 (= 13,861 for 167 items); the real graph has E = 6,260
(density 0.45). For this dataset Σkᵢ² = 113,378 and Σkᵢ(kᵢ−1)/2 = 37,686 pair updates, because
baskets are small (mean 2.54 distinct items). If baskets were much larger, the Σkᵢ² term would
dominate.

A heap (`heapq.nlargest`) would make the recommendation step O(d log K) instead of O(d log d).
With d ≤ 166 the difference is negligible, so a full sort is used for clarity.

## 5. Measured running time (separate from Big-O)

From `evidence/algorithm/graph_build_benchmark.csv` (best of 5 runs, regenerated in the final round on
2026-12-12 in the development container, Python 3.11.18; times will differ between runs and computers):

| Share of baskets | Baskets | Pair updates | Edges | Build time (s) | µs per pair update |
|---|---|---|---|---|---|
| 25% | 3,740 | 9,495 | 3,387 | 0.0105 | 1.11 |
| 50% | 7,481 | 18,941 | 4,727 | 0.0200 | 1.06 |
| 75% | 11,222 | 28,493 | 5,639 | 0.0299 | 1.05 |
| 100% | 14,963 | 37,686 | 6,260 | 0.0403 | 1.07 |

The time per pair update is almost constant, which is consistent with construction being linear in
the number of pair updates (the Σkᵢ² term). Big-O describes how cost grows; the seconds depend on
hardware, Python version and background load. A single recommendation took under 2 ms in the
logged runs. Loading the rows from SQLite (about 90 ms here) costs more than building the graph.

## 6. Why a weighted graph instead of only an item frequency list

* A frequency list answers "how popular is X?" but cannot answer "what is bought **with** X?".
* The graph stores every pairwise relationship once (O(V + E)) and gives a selected item's
  related items by a direct neighbour look-up, without rescanning baskets.
* Node counts and edge weights are exactly the quantities needed for support, confidence and lift.
* The same structure supports network visualisation, filtering by scope and future graph methods
  (communities, centrality, random-walk recommenders).

## 7. Alternatives compared

| Structure | Strengths here | Weaknesses here |
|---|---|---|
| **Weighted graph (chosen)** | Natural model of pairwise relationships; O(1) average edge/neighbour access; supports all three metrics and network charts. | Memory O(V + E); pairs only (larger itemsets need another method). |
| Heap | Efficient Top-K (O(d log K)) once scores exist. | Does not store relationships; would still need a graph/dictionary to compute scores; rebuilt per query. Useful as a complement. |
| Tree (e.g. FP-tree, BST) | FP-tree finds frequent itemsets of any size with compact storage; BST keeps sorted order. | More complex to build and explain; for pairs and small baskets it offers no advantage; ranking neighbours still needs sorting. |
| Dense co-occurrence matrix (V × V) | Simple O(1) look-up. | O(V²) space even for absent pairs; harder to list neighbours sparsely. |

## 8. Findings on the real data (from `evidence/analysis_results.md`)

* Strongest pairs: other vegetables + whole milk (222 baskets, 1.48% of baskets), rolls/buns + whole
  milk (209), soda + whole milk (174), whole milk + yogurt (167).
* `whole milk` co-occurs with 155 different items, but its lift with the most frequent partners is
  below 1 (e.g. other vegetables 0.77, rolls/buns 0.80). These items are frequent on their own, so
  being in the same basket is common but not more common than chance would suggest.
* With a minimum of 20 shared baskets, the highest-lift partners of whole milk are semi-finished
  bread (1.11), detergent (1.03) and ham (1.01): close to 1, i.e. weak associations. Small baskets
  (67.4% contain 2 records) limit how strong pairwise associations can appear.
* This illustrates why ranking options and a minimum co-occurrence threshold are provided: the
  count ranking shows what is commonly bought together; lift shows what is bought together more
  than expected; neither implies causation.

## 9. AI-ready dataset

`AlgorithmService.binary_matrix()` builds a basket × item matrix from the database for the current
scope: rows = basket IDs (index, not a feature), columns = items (alphabetical), value 1 if the
basket contains the item, else 0 (`int8`). Real data: 14,963 × 167, 38,006 ones (density 1.52%).
Exported as `exports/ai_ready_basket_matrix.csv`; it is the standard input for Apriori/FP-Growth
association-rule mining, market basket analysis and item-based recommender systems.
