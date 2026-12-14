"""Basket statistics computed with SQL aggregation (plus small pandas steps).

Terminology used throughout the system
--------------------------------------
* purchase record   : one observation of an item in the source data. In SQL
                      this is ``SUM(observed_count)``.
* basket-item row   : one distinct (basket, item) pair, i.e. ``COUNT(*)`` on
                      ``basket_items``.
* basket            : all items of one member on one date (one transaction).
* basket size       : purchase records in a basket (``SUM(observed_count)``).
* distinct items    : different items in a basket (``COUNT(*)``).

Every method accepts an optional ``BasketFilter`` so a whole page of results
describes the same set of baskets.
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from src.activity_logger import ActivityLogger
from src.database_manager import DatabaseManager
from src.query_filters import BasketFilter
from src.validators import ValidationError, normalise_item_name, validate_positive_int

MEMBER_SORT_COLUMNS = {
    "baskets": "baskets DESC, purchase_records DESC, member_id ASC",
    "purchase_records": "purchase_records DESC, baskets DESC, member_id ASC",
}


class BasketAnalytics:
    """Descriptive analytics on the baskets selected by a filter."""

    def __init__(self, database: DatabaseManager, logger: ActivityLogger | None = None) -> None:
        self.db = database
        self.logger = logger

    # ------------------------------------------------------------- helpers
    @staticmethod
    def _scope(basket_filter: BasketFilter | None) -> tuple[str, list[Any]]:
        flt = (basket_filter or BasketFilter()).validated()
        return flt.scope_cte()

    def _query(
        self, body: str, basket_filter: BasketFilter | None, extra: list[Any] | None = None
    ) -> pd.DataFrame:
        scope_sql, params = self._scope(basket_filter)
        return self.db.query_dataframe(scope_sql + body, [*params, *(extra or [])])

    # ------------------------------------------------------------ overview
    def overview(self, basket_filter: BasketFilter | None = None) -> dict[str, Any]:
        """Headline statistics for the current scope."""
        totals = self._query(
            """
            SELECT COALESCE(SUM(bi.observed_count), 0)   AS total_observed_records,
                   COUNT(*)                              AS basket_item_rows,
                   COUNT(DISTINCT t.member_id)           AS unique_members,
                   COUNT(DISTINCT bi.item_id)            AS unique_items,
                   COUNT(DISTINCT t.transaction_id)      AS total_baskets,
                   MIN(t.transaction_date)               AS first_date,
                   MAX(t.transaction_date)               AS last_date
            FROM scope AS s
            JOIN transactions AS t  ON t.transaction_id = s.transaction_id
            JOIN basket_items AS bi ON bi.transaction_id = s.transaction_id;
            """,
            basket_filter,
        ).iloc[0]
        sizes = self.basket_sizes(basket_filter)
        result: dict[str, Any] = {
            "total_observed_records": int(totals["total_observed_records"]),
            "basket_item_rows": int(totals["basket_item_rows"]),
            "unique_members": int(totals["unique_members"]),
            "unique_items": int(totals["unique_items"]),
            "total_baskets": int(totals["total_baskets"]),
            "first_date": totals["first_date"],
            "last_date": totals["last_date"],
        }
        if sizes.empty:
            result.update(
                {
                    "average_basket_size": 0.0,
                    "median_basket_size": 0.0,
                    "min_basket_size": 0,
                    "max_basket_size": 0,
                    "average_distinct_items": 0.0,
                }
            )
        else:
            # SQLite has no MEDIAN function, so the median is taken in pandas
            # from the per-basket sizes that SQL already aggregated.
            result.update(
                {
                    "average_basket_size": round(float(sizes["basket_size"].mean()), 4),
                    "median_basket_size": float(sizes["basket_size"].median()),
                    "min_basket_size": int(sizes["basket_size"].min()),
                    "max_basket_size": int(sizes["basket_size"].max()),
                    "average_distinct_items": round(float(sizes["distinct_items"].mean()), 4),
                }
            )
        return result

    def basket_sizes(self, basket_filter: BasketFilter | None = None) -> pd.DataFrame:
        """One row per basket with its size and number of distinct items."""
        return self._query(
            """
            SELECT t.transaction_id AS basket_id, t.member_id, t.transaction_date,
                   bs.basket_size, bs.distinct_items
            FROM scope AS s
            JOIN transactions AS t  ON t.transaction_id = s.transaction_id
            JOIN basket_sizes AS bs ON bs.transaction_id = s.transaction_id
            ORDER BY t.transaction_date, t.member_id;
            """,
            basket_filter,
        )

    # ------------------------------------------------------ item popularity
    def item_popularity(
        self, basket_filter: BasketFilter | None = None, top_n: int | None = 10, least: bool = False
    ) -> pd.DataFrame:
        """Purchase records, baskets containing and basket share per item.

        Ties are broken by item name so the order is always the same.
        """
        order = "purchase_records ASC, item_name ASC" if least else "purchase_records DESC, item_name ASC"
        limit_clause, extra = self._limit(top_n)
        return self._query(
            f"""
            , scope_total AS (SELECT COUNT(*) AS basket_total FROM scope)
            SELECT i.item_name,
                   SUM(bi.observed_count)            AS purchase_records,
                   COUNT(DISTINCT bi.transaction_id) AS baskets_containing,
                   ROUND(100.0 * COUNT(DISTINCT bi.transaction_id) / st.basket_total, 2)
                                                     AS basket_percentage
            FROM scope AS s
            JOIN basket_items AS bi ON bi.transaction_id = s.transaction_id
            JOIN items AS i         ON i.item_id = bi.item_id
            CROSS JOIN scope_total AS st
            GROUP BY i.item_id, i.item_name, st.basket_total
            ORDER BY {order}
            {limit_clause};
            """,
            basket_filter,
            extra,
        )

    # ------------------------------------------------------ member activity
    def member_activity(
        self, basket_filter: BasketFilter | None = None, top_n: int | None = 10, sort_by: str = "baskets"
    ) -> pd.DataFrame:
        """Baskets, purchase records and average basket size per member."""
        if sort_by not in MEMBER_SORT_COLUMNS:
            raise ValidationError(f"Cannot sort members by '{sort_by}'.")
        limit_clause, extra = self._limit(top_n)
        return self._query(
            f"""
            SELECT t.member_id,
                   COUNT(DISTINCT t.transaction_id)                 AS baskets,
                   SUM(bi.observed_count)                           AS purchase_records,
                   COUNT(DISTINCT bi.item_id)                       AS distinct_items,
                   ROUND(1.0 * SUM(bi.observed_count) / COUNT(DISTINCT t.transaction_id), 2)
                                                                    AS average_basket_size,
                   MIN(t.transaction_date)                          AS first_visit,
                   MAX(t.transaction_date)                          AS last_visit
            FROM scope AS s
            JOIN transactions AS t  ON t.transaction_id = s.transaction_id
            JOIN basket_items AS bi ON bi.transaction_id = s.transaction_id
            GROUP BY t.member_id
            ORDER BY {MEMBER_SORT_COLUMNS[sort_by]}
            {limit_clause};
            """,
            basket_filter,
            extra,
        )

    def repeat_purchases(
        self, basket_filter: BasketFilter | None = None, min_dates: int = 2, top_n: int | None = 20
    ) -> pd.DataFrame:
        """Member-item pairs bought on at least ``min_dates`` different dates."""
        min_dates = validate_positive_int(min_dates, "Minimum number of dates")
        limit_clause, extra = self._limit(top_n)
        return self._query(
            f"""
            SELECT t.member_id,
                   i.item_name,
                   COUNT(DISTINCT t.transaction_date) AS purchase_dates,
                   SUM(bi.observed_count)             AS purchase_records,
                   MIN(t.transaction_date)            AS first_date,
                   MAX(t.transaction_date)            AS last_date
            FROM scope AS s
            JOIN transactions AS t  ON t.transaction_id = s.transaction_id
            JOIN basket_items AS bi ON bi.transaction_id = s.transaction_id
            JOIN items AS i         ON i.item_id = bi.item_id
            GROUP BY t.member_id, i.item_id, i.item_name
            HAVING COUNT(DISTINCT t.transaction_date) >= ?
            ORDER BY purchase_dates DESC, purchase_records DESC, t.member_id ASC, i.item_name ASC
            {limit_clause};
            """,
            basket_filter,
            [min_dates, *extra],
        )

    def repeat_purchase_by_item(
        self, basket_filter: BasketFilter | None = None, top_n: int | None = 20
    ) -> pd.DataFrame:
        """For each item: how many of its buyers bought it on two or more dates."""
        limit_clause, extra = self._limit(top_n)
        return self._query(
            f"""
            , member_item AS (
                SELECT t.member_id, bi.item_id, COUNT(DISTINCT t.transaction_date) AS purchase_dates
                FROM scope AS s
                JOIN transactions AS t  ON t.transaction_id = s.transaction_id
                JOIN basket_items AS bi ON bi.transaction_id = s.transaction_id
                GROUP BY t.member_id, bi.item_id
            )
            SELECT i.item_name,
                   COUNT(*)                                              AS buyers,
                   SUM(CASE WHEN mi.purchase_dates >= 2 THEN 1 ELSE 0 END) AS repeat_buyers,
                   ROUND(100.0 * SUM(CASE WHEN mi.purchase_dates >= 2 THEN 1 ELSE 0 END) / COUNT(*), 2)
                                                                         AS repeat_buyer_percentage,
                   ROUND(AVG(mi.purchase_dates), 3)                      AS average_dates_per_buyer
            FROM member_item AS mi
            JOIN items AS i ON i.item_id = mi.item_id
            GROUP BY i.item_id, i.item_name
            ORDER BY repeat_buyers DESC, repeat_buyer_percentage DESC, i.item_name ASC
            {limit_clause};
            """,
            basket_filter,
            extra,
        )

    def repeat_purchase_summary(self, basket_filter: BasketFilter | None = None) -> dict[str, Any]:
        """Overall repeat-purchase figures for the scope."""
        row = self._query(
            """
            , member_item AS (
                SELECT t.member_id, bi.item_id, COUNT(DISTINCT t.transaction_date) AS purchase_dates
                FROM scope AS s
                JOIN transactions AS t  ON t.transaction_id = s.transaction_id
                JOIN basket_items AS bi ON bi.transaction_id = s.transaction_id
                GROUP BY t.member_id, bi.item_id
            ),
            member_visits AS (
                SELECT t.member_id, COUNT(*) AS baskets
                FROM scope AS s JOIN transactions AS t ON t.transaction_id = s.transaction_id
                GROUP BY t.member_id
            )
            SELECT (SELECT COUNT(*) FROM member_item)                              AS member_item_pairs,
                   (SELECT COUNT(*) FROM member_item WHERE purchase_dates >= 2)    AS repeated_member_item_pairs,
                   (SELECT COUNT(DISTINCT member_id) FROM member_item WHERE purchase_dates >= 2)
                                                                                   AS members_with_repeat_item,
                   (SELECT COUNT(*) FROM member_visits)                            AS members,
                   (SELECT COUNT(*) FROM member_visits WHERE baskets >= 2)         AS returning_members,
                   (SELECT ROUND(AVG(baskets), 3) FROM member_visits)              AS average_baskets_per_member;
            """,
            basket_filter,
        ).iloc[0]
        pairs = int(row["member_item_pairs"] or 0)
        members = int(row["members"] or 0)
        return {
            "member_item_pairs": pairs,
            "repeated_member_item_pairs": int(row["repeated_member_item_pairs"] or 0),
            "repeat_pair_percentage": (
                round(100.0 * int(row["repeated_member_item_pairs"] or 0) / pairs, 2) if pairs else 0.0
            ),
            "members": members,
            "members_with_repeat_item": int(row["members_with_repeat_item"] or 0),
            "returning_members": int(row["returning_members"] or 0),
            "returning_member_percentage": (
                round(100.0 * int(row["returning_members"] or 0) / members, 2) if members else 0.0
            ),
            "average_baskets_per_member": float(row["average_baskets_per_member"] or 0.0),
        }

    # ---------------------------------------------------------- time trends
    def daily_activity(
        self, basket_filter: BasketFilter | None = None, fill_missing: bool = True
    ) -> pd.DataFrame:
        """Baskets and purchase records per day in date order.

        With ``fill_missing`` every calendar day between the first and last
        date in scope is listed; days without baskets get 0 and
        ``has_records = False``.
        """
        frame = self._query(
            """
            SELECT t.transaction_date                AS date,
                   COUNT(DISTINCT t.transaction_id)  AS baskets,
                   SUM(bi.observed_count)            AS purchase_records
            FROM scope AS s
            JOIN transactions AS t  ON t.transaction_id = s.transaction_id
            JOIN basket_items AS bi ON bi.transaction_id = s.transaction_id
            GROUP BY t.transaction_date
            ORDER BY t.transaction_date;
            """,
            basket_filter,
        )
        frame["has_records"] = True
        if fill_missing and not frame.empty:
            all_days = pd.date_range(frame["date"].min(), frame["date"].max(), freq="D").strftime("%Y-%m-%d")
            frame = (
                frame.set_index("date")
                .reindex(all_days)
                .fillna({"baskets": 0, "purchase_records": 0, "has_records": False})
                .rename_axis("date")
                .reset_index()
            )
            frame[["baskets", "purchase_records"]] = frame[["baskets", "purchase_records"]].astype("int64")
            frame["has_records"] = frame["has_records"].astype(bool)
        return frame

    def monthly_activity(
        self, basket_filter: BasketFilter | None = None, fill_missing: bool = True
    ) -> pd.DataFrame:
        """Baskets, purchase records and members per calendar month (YYYY-MM order)."""
        frame = self._query(
            """
            SELECT strftime('%Y-%m', t.transaction_date) AS month,
                   COUNT(DISTINCT t.transaction_id)      AS baskets,
                   SUM(bi.observed_count)                AS purchase_records,
                   COUNT(DISTINCT t.member_id)           AS active_members
            FROM scope AS s
            JOIN transactions AS t  ON t.transaction_id = s.transaction_id
            JOIN basket_items AS bi ON bi.transaction_id = s.transaction_id
            GROUP BY month
            ORDER BY month;
            """,
            basket_filter,
        )
        frame["has_records"] = True
        if fill_missing and not frame.empty:
            months = pd.period_range(frame["month"].min(), frame["month"].max(), freq="M").strftime("%Y-%m")
            frame = (
                frame.set_index("month")
                .reindex(months)
                .fillna({"baskets": 0, "purchase_records": 0, "active_members": 0, "has_records": False})
                .rename_axis("month")
                .reset_index()
            )
            for column in ("baskets", "purchase_records", "active_members"):
                frame[column] = frame[column].astype("int64")
            frame["has_records"] = frame["has_records"].astype(bool)
        return frame

    def yearly_comparison(self, basket_filter: BasketFilter | None = None) -> pd.DataFrame:
        """Year-by-year totals and averages."""
        return self._query(
            """
            SELECT CAST(strftime('%Y', t.transaction_date) AS INTEGER) AS year,
                   COUNT(DISTINCT t.transaction_id)                     AS baskets,
                   SUM(bi.observed_count)                               AS purchase_records,
                   COUNT(DISTINCT t.member_id)                          AS active_members,
                   COUNT(DISTINCT bi.item_id)                           AS distinct_items,
                   ROUND(1.0 * SUM(bi.observed_count) / COUNT(DISTINCT t.transaction_id), 3)
                                                                        AS average_basket_size
            FROM scope AS s
            JOIN transactions AS t  ON t.transaction_id = s.transaction_id
            JOIN basket_items AS bi ON bi.transaction_id = s.transaction_id
            GROUP BY year
            ORDER BY year;
            """,
            basket_filter,
        )

    def item_monthly_trend(self, item_name: str, basket_filter: BasketFilter | None = None) -> pd.DataFrame:
        """Monthly purchase records of one item and the share of that month's baskets."""
        name = normalise_item_name(item_name)
        frame = self._query(
            """
            , month_baskets AS (
                SELECT strftime('%Y-%m', t.transaction_date) AS month, COUNT(*) AS baskets_in_month
                FROM scope AS s JOIN transactions AS t ON t.transaction_id = s.transaction_id
                GROUP BY month
            ),
            item_rows AS (
                SELECT strftime('%Y-%m', t.transaction_date) AS month,
                       SUM(bi.observed_count)            AS purchase_records,
                       COUNT(DISTINCT bi.transaction_id) AS baskets_containing
                FROM scope AS s
                JOIN transactions AS t  ON t.transaction_id = s.transaction_id
                JOIN basket_items AS bi ON bi.transaction_id = s.transaction_id
                JOIN items AS i         ON i.item_id = bi.item_id
                WHERE i.item_name = ?
                GROUP BY month
            )
            SELECT mb.month,
                   COALESCE(ir.purchase_records, 0)   AS purchase_records,
                   COALESCE(ir.baskets_containing, 0) AS baskets_containing,
                   mb.baskets_in_month,
                   ROUND(100.0 * COALESCE(ir.baskets_containing, 0) / mb.baskets_in_month, 2)
                                                     AS basket_percentage
            FROM month_baskets AS mb
            LEFT JOIN item_rows AS ir ON ir.month = mb.month
            ORDER BY mb.month;
            """,
            basket_filter,
            [name],
        )
        return frame

    # ---------------------------------------------------------- basket size
    def basket_size_distribution(
        self, basket_filter: BasketFilter | None = None, by: str = "basket_size"
    ) -> pd.DataFrame:
        """Number and percentage of baskets for each basket size."""
        if by not in ("basket_size", "distinct_items"):
            raise ValidationError("Distribution must be by 'basket_size' or 'distinct_items'.")
        return self._query(
            f"""
            , sized AS (
                SELECT bs.{by} AS size_value
                FROM scope AS s JOIN basket_sizes AS bs ON bs.transaction_id = s.transaction_id
            )
            SELECT size_value AS {by},
                   COUNT(*)   AS basket_count,
                   ROUND(100.0 * COUNT(*) / (SELECT COUNT(*) FROM sized), 2) AS percentage
            FROM sized
            GROUP BY size_value
            ORDER BY size_value;
            """,
            basket_filter,
        )

    def largest_baskets(self, basket_filter: BasketFilter | None = None, top_n: int = 5) -> pd.DataFrame:
        """The biggest baskets with their item lists."""
        limit_clause, extra = self._limit(top_n)
        return self._query(
            f"""
            , ranked AS (
                SELECT bs.transaction_id, bs.basket_size, bs.distinct_items
                FROM scope AS s JOIN basket_sizes AS bs ON bs.transaction_id = s.transaction_id
                ORDER BY bs.basket_size DESC, bs.distinct_items DESC, bs.transaction_id ASC
                {limit_clause}
            )
            SELECT r.transaction_id AS basket_id, t.member_id, t.transaction_date,
                   r.basket_size, r.distinct_items,
                   GROUP_CONCAT(i.item_name || ' x' || bi.observed_count, ', ') AS items
            FROM ranked AS r
            JOIN transactions AS t  ON t.transaction_id = r.transaction_id
            JOIN basket_items AS bi ON bi.transaction_id = r.transaction_id
            JOIN items AS i         ON i.item_id = bi.item_id
            GROUP BY r.transaction_id, t.member_id, t.transaction_date, r.basket_size, r.distinct_items
            ORDER BY r.basket_size DESC, r.distinct_items DESC, r.transaction_id ASC;
            """,
            basket_filter,
            extra,
        )

    # --------------------------------------------- SQL cross-check for pairs
    def item_pairs_sql(
        self, basket_filter: BasketFilter | None = None, top_n: int | None = 10
    ) -> pd.DataFrame:
        """Item pairs counted with a SQL self-join.

        ``a.item_id < b.item_id`` keeps each unordered pair once and excludes
        self-pairs. Each basket contributes at most 1 to a pair because the
        primary key (transaction_id, item_id) makes items unique per basket.
        This is an independent check on the graph algorithm.
        """
        limit_clause, extra = self._limit(top_n)
        return self._query(
            f"""
            , scope_total AS (SELECT COUNT(*) AS basket_total FROM scope)
            SELECT MIN(ia.item_name, ib.item_name) AS item_a,
                   MAX(ia.item_name, ib.item_name) AS item_b,
                   COUNT(*)     AS cooccurrence_baskets,
                   ROUND(100.0 * COUNT(*) / st.basket_total, 3) AS basket_percentage
            FROM scope AS s
            JOIN basket_items AS a ON a.transaction_id = s.transaction_id
            JOIN basket_items AS b ON b.transaction_id = a.transaction_id AND a.item_id < b.item_id
            JOIN items AS ia ON ia.item_id = a.item_id
            JOIN items AS ib ON ib.item_id = b.item_id
            CROSS JOIN scope_total AS st
            GROUP BY a.item_id, b.item_id, ia.item_name, ib.item_name, st.basket_total
            ORDER BY cooccurrence_baskets DESC, item_a ASC, item_b ASC
            {limit_clause};
            """,
            basket_filter,
            extra,
        )

    @staticmethod
    def _limit(top_n: int | None) -> tuple[str, list[Any]]:
        if top_n is None:
            return "", []
        return "LIMIT ?", [validate_positive_int(top_n, "Number of rows", 100000)]
