"""Filter conditions shared by searches, analytics, algorithms and exports.

A ``BasketFilter`` turns the user's choices into a SQL Common Table
Expression (CTE) called ``scope`` that lists the IDs of the selected baskets.
Every analysis joins to ``scope``, so all tables, charts and recommendations
on a page describe exactly the same set of baskets.

Only fixed SQL fragments written in this module are joined together; every
value supplied by the user is passed separately as a ``?`` parameter.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from src.validators import (
    ValidationError,
    normalise_item_name,
    parse_iso_date,
    to_iso,
    validate_member_number,
    validate_positive_int,
)

FULL_BASKET = "full_basket"
MATCHING_ITEMS = "matching_items"
ITEM_SCOPES = {
    FULL_BASKET: "Whole baskets that contain the item",
    MATCHING_ITEMS: "Only the matching item rows",
}

BASKET_SIZES_CTE = """basket_sizes AS (
    SELECT transaction_id,
           SUM(observed_count) AS basket_size,
           COUNT(*)            AS distinct_items
    FROM basket_items
    GROUP BY transaction_id
)"""


@dataclass(frozen=True)
class BasketFilter:
    """User-selected filter conditions. ``None`` means "no condition"."""

    member_id: int | None = None
    item_name: str | None = None
    specific_date: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    min_basket_size: int | None = None
    max_basket_size: int | None = None
    month: int | None = None
    year: int | None = None
    item_scope: str = FULL_BASKET

    def validated(self) -> "BasketFilter":
        """Return a copy with every value checked and converted to its stored form."""
        member = None if self.member_id in (None, "") else validate_member_number(self.member_id)
        item = None if self.item_name in (None, "") else normalise_item_name(self.item_name)
        specific = None if self.specific_date in (None, "") else to_iso(self.specific_date)
        start = None if self.start_date in (None, "") else to_iso(self.start_date)
        end = None if self.end_date in (None, "") else to_iso(self.end_date)
        if start and end and parse_iso_date(start) > parse_iso_date(end):
            raise ValidationError("The start date must be on or before the end date.")
        min_size = (
            None
            if self.min_basket_size in (None, "")
            else validate_positive_int(self.min_basket_size, "Minimum basket size")
        )
        max_size = (
            None
            if self.max_basket_size in (None, "")
            else validate_positive_int(self.max_basket_size, "Maximum basket size")
        )
        if min_size and max_size and min_size > max_size:
            raise ValidationError("The minimum basket size cannot be larger than the maximum.")
        month = None if self.month in (None, "") else validate_positive_int(self.month, "Month", 12)
        year = None if self.year in (None, "") else validate_positive_int(self.year, "Year", 9999)
        if self.item_scope not in ITEM_SCOPES:
            raise ValidationError(f"Unknown item filter scope '{self.item_scope}'.")
        return replace(
            self,
            member_id=member,
            item_name=item,
            specific_date=specific,
            start_date=start,
            end_date=end,
            min_basket_size=min_size,
            max_basket_size=max_size,
            month=month,
            year=year,
        )

    def is_empty(self) -> bool:
        """True when no condition is set (the whole database is in scope)."""
        return all(
            value is None
            for value in (
                self.member_id,
                self.item_name,
                self.specific_date,
                self.start_date,
                self.end_date,
                self.min_basket_size,
                self.max_basket_size,
                self.month,
                self.year,
            )
        )

    def describe(self) -> list[str]:
        """Plain-English description of the active conditions."""
        parts: list[str] = []
        if self.member_id is not None:
            parts.append(f"Member = {self.member_id}")
        if self.item_name:
            scope = "whole baskets containing" if self.item_scope == FULL_BASKET else "only rows for"
            parts.append(f"Item: {scope} '{self.item_name}'")
        if self.specific_date:
            parts.append(f"Date = {self.specific_date}")
        if self.start_date:
            parts.append(f"From {self.start_date}")
        if self.end_date:
            parts.append(f"To {self.end_date}")
        if self.min_basket_size is not None:
            parts.append(f"Basket size >= {self.min_basket_size}")
        if self.max_basket_size is not None:
            parts.append(f"Basket size <= {self.max_basket_size}")
        if self.month is not None:
            parts.append(f"Month = {self.month:02d}")
        if self.year is not None:
            parts.append(f"Year = {self.year}")
        return parts or ["No filters (all baskets)"]

    def cache_key(self) -> tuple[Any, ...]:
        """Hashable representation used for caching results."""
        return (
            self.member_id,
            self.item_name,
            self.specific_date,
            self.start_date,
            self.end_date,
            self.min_basket_size,
            self.max_basket_size,
            self.month,
            self.year,
            self.item_scope,
        )

    def scope_cte(self) -> tuple[str, list[Any]]:
        """Return ``WITH basket_sizes AS (...), scope AS (...)`` and its parameters.

        The CTE selects basket IDs. When an item is chosen, the whole basket is
        kept (all its items), so co-occurrence relationships stay intact.
        """
        conditions: list[str] = []
        params: list[Any] = []
        if self.member_id is not None:
            conditions.append("t.member_id = ?")
            params.append(self.member_id)
        if self.specific_date:
            conditions.append("t.transaction_date = ?")
            params.append(self.specific_date)
        if self.start_date and self.end_date:
            conditions.append("t.transaction_date BETWEEN ? AND ?")
            params.extend([self.start_date, self.end_date])
        elif self.start_date:
            conditions.append("t.transaction_date >= ?")
            params.append(self.start_date)
        elif self.end_date:
            conditions.append("t.transaction_date <= ?")
            params.append(self.end_date)
        if self.month is not None:
            conditions.append("CAST(strftime('%m', t.transaction_date) AS INTEGER) = ?")
            params.append(self.month)
        if self.year is not None:
            conditions.append("CAST(strftime('%Y', t.transaction_date) AS INTEGER) = ?")
            params.append(self.year)
        if self.min_basket_size is not None:
            conditions.append("bs.basket_size >= ?")
            params.append(self.min_basket_size)
        if self.max_basket_size is not None:
            conditions.append("bs.basket_size <= ?")
            params.append(self.max_basket_size)
        if self.item_name:
            conditions.append(
                "t.transaction_id IN ("
                "SELECT fbi.transaction_id FROM basket_items AS fbi "
                "JOIN items AS fi ON fi.item_id = fbi.item_id WHERE fi.item_name = ?)"
            )
            params.append(self.item_name)

        where_clause = " AND ".join(conditions) if conditions else "1 = 1"
        sql = (
            f"WITH {BASKET_SIZES_CTE},\n"
            "scope AS (\n"
            "    SELECT t.transaction_id\n"
            "    FROM transactions AS t\n"
            "    JOIN basket_sizes AS bs ON bs.transaction_id = t.transaction_id\n"
            f"    WHERE {where_clause}\n"
            ")\n"
        )
        return sql, params
