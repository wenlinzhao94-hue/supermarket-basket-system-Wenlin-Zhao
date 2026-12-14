"""Matplotlib charts for the dashboard, analytics pages and reports."""

from __future__ import annotations

import io
import re
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # draw off-screen; works in Streamlit, tests and terminals

import matplotlib.pyplot as plt  # noqa: E402  (must follow matplotlib.use)
import networkx as nx  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402

from src.activity_logger import ActivityLogger  # noqa: E402

EMPTY_MESSAGE = "No data available for the current selection"


class VisualisationService:
    """Create consistent, labelled charts and save them as PNG files."""

    def __init__(
        self,
        charts_dir: Path,
        dpi: int = 300,
        figure_size: tuple[float, float] = (10, 6),
        primary_colour: str = "#257de0",
        secondary_colour: str = "#f47230",
        text_colour: str = "#191919",
        muted_colour: str = "#666666",
        logger: ActivityLogger | None = None,
    ) -> None:
        self.charts_dir = Path(charts_dir)
        self.charts_dir.mkdir(parents=True, exist_ok=True)
        self.dpi = dpi
        self.figure_size = figure_size
        self.primary = primary_colour
        self.secondary = secondary_colour
        self.text = text_colour
        self.muted = muted_colour
        self.logger = logger

    # -------------------------------------------------------------- helpers
    def _new_figure(self, height: float | None = None) -> tuple[Figure, plt.Axes]:
        figure, axes = plt.subplots(figsize=(self.figure_size[0], height or self.figure_size[1]))
        figure.patch.set_facecolor("white")
        axes.set_facecolor("white")
        for side in ("top", "right"):
            axes.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            axes.spines[side].set_color("#bbbbbb")
        axes.tick_params(colors=self.text, labelsize=10)
        axes.grid(axis="both", color="#e6e6e6", linewidth=0.8)
        axes.set_axisbelow(True)
        return figure, axes

    def _title(self, axes: plt.Axes, title: str, subtitle: str = "") -> None:
        axes.set_title(
            title, loc="left", fontsize=14, fontweight="bold", color=self.text, pad=22 if subtitle else 12
        )
        if subtitle:
            axes.text(
                0, 1.02, subtitle, transform=axes.transAxes, fontsize=9.5, color=self.muted, va="bottom"
            )

    def _empty(self, title: str, subtitle: str = "") -> Figure:
        figure, axes = self._new_figure(height=4)
        axes.set_xticks([])
        axes.set_yticks([])
        axes.grid(False)
        for spine in axes.spines.values():
            spine.set_visible(False)
        self._title(axes, title, subtitle)
        axes.text(
            0.5,
            0.5,
            EMPTY_MESSAGE,
            ha="center",
            va="center",
            fontsize=13,
            color=self.muted,
            transform=axes.transAxes,
        )
        return figure

    @staticmethod
    def _scope_text(scope: str) -> str:
        return f"Scope: {scope}" if scope else "Scope: all baskets"

    # --------------------------------------------------------------- charts
    def top_items_chart(self, items: pd.DataFrame, scope: str = "", top_n: int = 10) -> Figure:
        """1. Horizontal bar chart of the most frequently purchased items."""
        title = f"Top {top_n} Most Frequently Purchased Items"
        if items.empty:
            return self._empty(title, self._scope_text(scope))
        data = items.head(top_n).iloc[::-1]  # largest bar at the top
        figure, axes = self._new_figure(height=max(4.5, 0.45 * len(data) + 2))
        bars = axes.barh(data["item_name"], data["purchase_records"], color=self.primary, height=0.65)
        axes.bar_label(
            bars, labels=[f"{v:,}" for v in data["purchase_records"]], padding=4, fontsize=9, color=self.text
        )
        axes.set_xlabel("Purchase records (observed item records)", color=self.text)
        axes.set_ylabel("Item", color=self.text)
        axes.grid(axis="y", visible=False)
        axes.set_xlim(0, data["purchase_records"].max() * 1.12)
        self._title(axes, title, self._scope_text(scope))
        figure.tight_layout()
        return figure

    def monthly_activity_chart(self, monthly: pd.DataFrame, scope: str = "") -> Figure:
        """2. Line chart of baskets per month in calendar order."""
        title = "Monthly Basket Activity"
        if monthly.empty or monthly["baskets"].sum() == 0:
            return self._empty(title, self._scope_text(scope))
        data = monthly.sort_values("month")
        figure, axes = self._new_figure()
        x_positions = range(len(data))
        axes.plot(x_positions, data["baskets"], color=self.primary, linewidth=2, marker="o", markersize=5)
        axes.set_xticks(list(x_positions))
        axes.set_xticklabels(data["month"], rotation=45, ha="right", fontsize=9)
        if len(data) > 24:
            for index, label in enumerate(axes.get_xticklabels()):
                label.set_visible(index % 3 == 0)
        peak = data.loc[data["baskets"].idxmax()]
        peak_position = list(data["month"]).index(peak["month"])
        axes.annotate(
            f"Peak: {int(peak['baskets']):,} baskets ({peak['month']})",
            xy=(peak_position, peak["baskets"]),
            xytext=(0, 12),
            textcoords="offset points",
            ha="center",
            fontsize=9,
            color=self.text,
        )
        axes.set_ylim(0, data["baskets"].max() * 1.18)
        axes.set_xlabel("Month (YYYY-MM)", color=self.text)
        axes.set_ylabel("Number of baskets", color=self.text)
        note = (
            "Months with no baskets in the scope are shown as 0."
            if "has_records" in data and (~data["has_records"]).any()
            else ""
        )
        self._title(axes, title, self._scope_text(scope) + (f"  |  {note}" if note else ""))
        figure.tight_layout()
        return figure

    def top_members_chart(self, members: pd.DataFrame, scope: str = "", top_n: int = 10) -> Figure:
        """3. Bar chart of the members with the most baskets."""
        title = f"Top {top_n} Most Active Members"
        if members.empty:
            return self._empty(title, self._scope_text(scope))
        data = members.head(top_n)
        figure, axes = self._new_figure()
        labels = [str(member) for member in data["member_id"]]
        bars = axes.bar(labels, data["baskets"], color=self.primary, width=0.65)
        axes.bar_label(
            bars, labels=[f"{int(v)}" for v in data["baskets"]], padding=3, fontsize=9, color=self.text
        )
        axes.set_xlabel("Member number", color=self.text)
        axes.set_ylabel("Number of baskets (shopping days)", color=self.text)
        axes.grid(axis="x", visible=False)
        axes.set_ylim(0, data["baskets"].max() * 1.15)
        self._title(axes, title, self._scope_text(scope) + "  |  ranked by baskets, then purchase records")
        figure.tight_layout()
        return figure

    def basket_size_chart(self, distribution: pd.DataFrame, scope: str = "") -> Figure:
        """4. Discrete bar chart of how many baskets have each size."""
        title = "Basket Size Distribution"
        if distribution.empty:
            return self._empty(title, self._scope_text(scope))
        size_column = "basket_size" if "basket_size" in distribution else "distinct_items"
        data = distribution.sort_values(size_column)
        figure, axes = self._new_figure()
        bars = axes.bar(data[size_column].astype(int), data["basket_count"], color=self.primary, width=0.7)
        if len(data) <= 15:
            axes.bar_label(
                bars,
                labels=[f"{int(c):,}\n({p:.1f}%)" for c, p in zip(data["basket_count"], data["percentage"])],
                padding=3,
                fontsize=8,
                color=self.text,
            )
        axes.set_xticks(data[size_column].astype(int))
        unit = "purchase records per basket" if size_column == "basket_size" else "distinct items per basket"
        axes.set_xlabel(f"Basket size ({unit})", color=self.text)
        axes.set_ylabel("Number of baskets", color=self.text)
        axes.grid(axis="x", visible=False)
        axes.set_ylim(0, data["basket_count"].max() * 1.2)
        self._title(axes, title, self._scope_text(scope))
        figure.tight_layout()
        return figure

    def item_pairs_chart(self, pairs: pd.DataFrame, scope: str = "", top_n: int = 10) -> Figure:
        """5. Horizontal bar chart of the most common item pairs."""
        title = f"Top {top_n} Most Common Item Combinations"
        if pairs.empty:
            return self._empty(title, self._scope_text(scope))
        data = pairs.head(top_n).iloc[::-1]
        labels = [f"{a}  +  {b}" for a, b in zip(data["item_a"], data["item_b"])]
        figure, axes = self._new_figure(height=max(4.5, 0.45 * len(data) + 2))
        bars = axes.barh(labels, data["cooccurrence_baskets"], color=self.secondary, height=0.65)
        axes.bar_label(
            bars,
            labels=[f"{int(v):,}" for v in data["cooccurrence_baskets"]],
            padding=4,
            fontsize=9,
            color=self.text,
        )
        axes.set_xlabel("Baskets containing both items", color=self.text)
        axes.set_ylabel("Item pair", color=self.text)
        axes.grid(axis="y", visible=False)
        axes.set_xlim(0, data["cooccurrence_baskets"].max() * 1.12)
        self._title(axes, title, self._scope_text(scope) + "  |  each basket counted once per pair")
        figure.tight_layout()
        return figure

    def network_chart(
        self,
        subgraph: nx.Graph,
        title: str = "Item Co-occurrence Network",
        focus_item: str | None = None,
        scope: str = "",
        note: str = "",
    ) -> Figure:
        """6. Weighted network: edge width and label show baskets shared by two items.

        ``note`` is an optional second caption line, e.g. how the items shown
        were selected (ranking metric, Top-K, minimum co-occurrence).
        """
        if subgraph.number_of_nodes() == 0:
            return self._empty(title, self._scope_text(scope))
        figure, axes = plt.subplots(figsize=(self.figure_size[0], self.figure_size[0] * 0.8))
        figure.patch.set_facecolor("white")
        axes.set_axis_off()
        if focus_item and subgraph.has_node(focus_item):
            others = sorted(node for node in subgraph.nodes if node != focus_item)
            positions = (
                nx.shell_layout(subgraph, nlist=[[focus_item], others]) if others else {focus_item: (0, 0)}
            )
        else:
            positions = nx.spring_layout(subgraph, seed=42, weight=None, k=2.5, iterations=200)

        # Fixed, non-zero axis limits. With two nodes on one horizontal line the
        # automatic y-range would be zero, which breaks rotated edge labels.
        xs = [x for x, _ in positions.values()]
        ys = [y for _, y in positions.values()]
        half_span = max(max(xs) - min(xs), max(ys) - min(ys), 1.0) / 2 + 0.3
        centre_x, centre_y = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
        axes.set_xlim(centre_x - half_span, centre_x + half_span)
        axes.set_ylim(centre_y - half_span, centre_y + half_span)

        weights = [data["weight"] for _, _, data in subgraph.edges(data=True)]
        max_weight = max(weights) if weights else 1
        widths = [1.0 + 7.0 * weight / max_weight for weight in weights]
        nx.draw_networkx_edges(subgraph, positions, ax=axes, width=widths, edge_color="#9db8d9", alpha=0.85)
        if subgraph.number_of_edges() <= 30:
            edge_labels = {(a, b): int(d["weight"]) for a, b, d in subgraph.edges(data=True)}
            nx.draw_networkx_edge_labels(
                subgraph,
                positions,
                edge_labels=edge_labels,
                ax=axes,
                font_size=8,
                font_color=self.text,
                bbox={"boxstyle": "round,pad=0.15", "fc": "white", "ec": "none", "alpha": 0.8},
            )
        counts = [subgraph.nodes[node].get("basket_count", 1) for node in subgraph.nodes]
        max_count = max(counts) if counts else 1
        sizes = [500 + 2200 * count / max_count for count in counts]
        colours = [self.secondary if node == focus_item else self.primary for node in subgraph.nodes]
        nx.draw_networkx_nodes(
            subgraph,
            positions,
            ax=axes,
            node_size=sizes,
            node_color=colours,
            edgecolors="white",
            linewidths=2,
        )
        label_positions = {node: (x, y - 0.11) for node, (x, y) in positions.items()}
        nx.draw_networkx_labels(
            subgraph,
            label_positions,
            ax=axes,
            font_size=9,
            font_color=self.text,
            bbox={"boxstyle": "round,pad=0.2", "fc": "white", "ec": "none", "alpha": 0.85},
        )
        legend = [
            Line2D(
                [0],
                [0],
                marker="o",
                color="w",
                markerfacecolor=self.primary,
                markersize=11,
                label="Item (size = baskets containing it)",
            ),
            Line2D(
                [0],
                [0],
                color="#9db8d9",
                linewidth=5,
                label="Edge (width/label = co-occurrence count: baskets with both items)",
            ),
        ]
        if focus_item:
            legend.insert(
                0,
                Line2D(
                    [0],
                    [0],
                    marker="o",
                    color="w",
                    markerfacecolor=self.secondary,
                    markersize=11,
                    label="Selected item",
                ),
            )
        axes.legend(
            handles=legend,
            loc="lower center",
            bbox_to_anchor=(0.5, -0.08),
            ncol=len(legend),
            frameon=False,
            fontsize=9,
        )
        axes.set_title(title, loc="left", fontsize=14, fontweight="bold", color=self.text, pad=22)
        axes.text(
            0,
            1.01,
            self._scope_text(scope)
            + f"  |  {subgraph.number_of_nodes()} items, {subgraph.number_of_edges()} edges shown",
            transform=axes.transAxes,
            fontsize=9.5,
            color=self.muted,
        )
        if note:
            axes.text(0, -0.13, note, transform=axes.transAxes, fontsize=9, color=self.muted)
        figure.tight_layout()
        return figure

    def item_trend_chart(self, trend: pd.DataFrame, item_name: str, scope: str = "") -> Figure:
        """Extra: monthly purchase records of one item."""
        title = f"Monthly Purchase Records: {item_name}"
        if trend.empty:
            return self._empty(title, self._scope_text(scope))
        figure, axes = self._new_figure()
        x_positions = range(len(trend))
        axes.plot(
            x_positions, trend["purchase_records"], color=self.primary, linewidth=2, marker="o", markersize=5
        )
        axes.set_xticks(list(x_positions))
        axes.set_xticklabels(trend["month"], rotation=45, ha="right", fontsize=9)
        axes.set_ylim(0, max(1, trend["purchase_records"].max()) * 1.15)
        axes.set_xlabel("Month (YYYY-MM)", color=self.text)
        axes.set_ylabel("Purchase records", color=self.text)
        self._title(axes, title, self._scope_text(scope))
        figure.tight_layout()
        return figure

    # ------------------------------------------------------------- output
    def save(self, figure: Figure, file_name: str) -> Path:
        """Save a figure as a high-resolution PNG and close it to free memory."""
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", file_name).strip("_") or "chart"
        if not safe.lower().endswith(".png"):
            safe += ".png"
        path = self.charts_dir / safe
        figure.savefig(path, dpi=self.dpi, bbox_inches="tight", facecolor="white")
        plt.close(figure)
        if self.logger:
            self.logger.log_action("CHART", f"Saved chart {path.name} ({self.dpi} DPI).")
        return path

    def to_png_bytes(self, figure: Figure, dpi: int | None = None) -> bytes:
        """Render a figure to PNG bytes (for download buttons) without closing it."""
        buffer = io.BytesIO()
        figure.savefig(buffer, format="png", dpi=dpi or self.dpi, bbox_inches="tight", facecolor="white")
        return buffer.getvalue()

    @staticmethod
    def close(figure: Figure) -> None:
        plt.close(figure)
