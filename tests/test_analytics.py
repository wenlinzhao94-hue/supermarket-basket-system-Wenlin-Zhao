"""Tests for BasketAnalytics using the small dataset with hand-calculated answers.

Small dataset (after cleaning, preserve mode):
    B1-20150105  member 1  milk x1, bread x2      size 3
    B1-20150210  member 1  milk x1, eggs x1       size 2
    B2-20150105  member 2  milk x1, bread x1      size 2
    B2-20141231  member 2  eggs x1                size 1
    B3-20150210  member 3  butter, milk, eggs     size 3
"""

from __future__ import annotations

import unittest

from src.query_filters import BasketFilter
from tests.helpers import TempSystemTestCase


class OverviewTests(TempSystemTestCase):
    def test_overview_counts(self) -> None:
        """ANA-01 Overview totals. Expected: 11 records, 10 basket-item rows, 3 members, 4 items, 5 baskets, 2014-12-31 to 2015-02-10."""
        o = self.analytics.overview()
        self.assertEqual(
            (
                o["total_observed_records"],
                o["basket_item_rows"],
                o["unique_members"],
                o["unique_items"],
                o["total_baskets"],
            ),
            (11, 10, 3, 4, 5),
        )
        self.assertEqual((o["first_date"], o["last_date"]), ("2014-12-31", "2015-02-10"))

    def test_basket_size_statistics(self) -> None:
        """ANA-02 Basket size statistics. Expected: mean 2.2, median 2, min 1, max 3; distribution {1:1, 2:2, 3:2}."""
        o = self.analytics.overview()
        self.assertAlmostEqual(o["average_basket_size"], 2.2)
        self.assertEqual((o["median_basket_size"], o["min_basket_size"], o["max_basket_size"]), (2.0, 1, 3))
        dist = self.analytics.basket_size_distribution()
        self.assertEqual(dict(zip(dist["basket_size"], dist["basket_count"])), {1: 1, 2: 2, 3: 2})
        self.assertAlmostEqual(dist["percentage"].sum(), 100.0)
        distinct = self.analytics.basket_size_distribution(by="distinct_items")
        self.assertEqual(dict(zip(distinct["distinct_items"], distinct["basket_count"])), {1: 1, 2: 3, 3: 1})


class ItemAndMemberTests(TempSystemTestCase):
    def test_item_frequency_and_tie_order(self) -> None:
        """ANA-03 Item popularity with a stable tie-break. Expected: milk 4, bread 3, eggs 3, butter 1 (bread before eggs alphabetically)."""
        items = self.analytics.item_popularity(top_n=None)
        self.assertEqual(list(items["item_name"]), ["milk", "bread", "eggs", "butter"])
        self.assertEqual(list(items["purchase_records"]), [4, 3, 3, 1])
        self.assertEqual(list(items["baskets_containing"]), [4, 2, 3, 1])
        self.assertAlmostEqual(float(items.iloc[0]["basket_percentage"]), 80.0)

    def test_least_frequent(self) -> None:
        """ANA-04 Least frequent items. Expected: butter first, then bread (tie with eggs broken by name)."""
        least = self.analytics.item_popularity(top_n=2, least=True)
        self.assertEqual(list(least["item_name"]), ["butter", "bread"])

    def test_member_activity(self) -> None:
        """ANA-05 Member activity separates baskets from purchase records. Expected: member 1 -> 2 baskets/5 records; member 2 -> 2/3; member 3 -> 1/3."""
        members = self.analytics.member_activity(top_n=None).set_index("member_id")
        self.assertEqual(list(members.index), [1, 2, 3])
        self.assertEqual((members.loc[1, "baskets"], members.loc[1, "purchase_records"]), (2, 5))
        self.assertEqual((members.loc[2, "baskets"], members.loc[2, "purchase_records"]), (2, 3))
        self.assertEqual((members.loc[3, "baskets"], members.loc[3, "purchase_records"]), (1, 3))
        self.assertAlmostEqual(float(members.loc[1, "average_basket_size"]), 2.5)
        by_records = self.analytics.member_activity(top_n=None, sort_by="purchase_records")
        self.assertEqual(int(by_records.iloc[0]["member_id"]), 1)

    def test_repeat_purchases(self) -> None:
        """ANA-06 Repeat purchases. Expected: only (member 1, milk) bought on 2 dates; 1 repeated pair of 9 member-item pairs."""
        repeats = self.analytics.repeat_purchases(min_dates=2, top_n=None)
        self.assertEqual(list(zip(repeats["member_id"], repeats["item_name"])), [(1, "milk")])
        summary = self.analytics.repeat_purchase_summary()
        self.assertEqual(summary["repeated_member_item_pairs"], 1)
        self.assertEqual(summary["member_item_pairs"], 9)  # 3 members x 3 different items each
        self.assertEqual(summary["returning_members"], 2)
        by_item = self.analytics.repeat_purchase_by_item(top_n=None).set_index("item_name")
        self.assertEqual(int(by_item.loc["milk", "repeat_buyers"]), 1)
        self.assertEqual(int(by_item.loc["milk", "buyers"]), 3)


class TimeTests(TempSystemTestCase):
    def test_monthly_order_and_zero_fill(self) -> None:
        """ANA-07 Monthly trend in calendar order. Expected: 2014-12 (1 basket), 2015-01 (2), 2015-02 (2); records 1, 5, 5."""
        monthly = self.analytics.monthly_activity()
        self.assertEqual(list(monthly["month"]), ["2014-12", "2015-01", "2015-02"])
        self.assertEqual(list(monthly["baskets"]), [1, 2, 2])
        self.assertEqual(list(monthly["purchase_records"]), [1, 5, 5])

    def test_daily_zero_fill_is_marked(self) -> None:
        """ANA-08 Daily activity lists empty days as 0 with has_records False. Expected: 42 days, 3 with records, total 5 baskets."""
        daily = self.analytics.daily_activity()
        self.assertEqual(len(daily), 42)  # 2014-12-31 .. 2015-02-10 inclusive
        self.assertEqual(int(daily["has_records"].sum()), 3)
        self.assertEqual(int(daily["baskets"].sum()), 5)
        self.assertEqual(daily["date"].tolist(), sorted(daily["date"].tolist()))

    def test_yearly_and_item_trend(self) -> None:
        """ANA-09 Yearly comparison and monthly trend of one item. Expected: 2014 -> 1 basket, 2015 -> 4; milk in 2015-01 = 2 records (100% of baskets)."""
        yearly = self.analytics.yearly_comparison().set_index("year")
        self.assertEqual(int(yearly.loc[2014, "baskets"]), 1)
        self.assertEqual(int(yearly.loc[2015, "baskets"]), 4)
        trend = self.analytics.item_monthly_trend(item_name="Milk").set_index("month")
        self.assertEqual(int(trend.loc["2015-01", "purchase_records"]), 2)
        self.assertAlmostEqual(float(trend.loc["2015-01", "basket_percentage"]), 100.0)
        self.assertEqual(int(trend.loc["2014-12", "purchase_records"]), 0)


class FilteredAnalyticsTests(TempSystemTestCase):
    def test_filtered_statistics(self) -> None:
        """ANA-10 Statistics respect the filter scope. Expected: year 2015 -> 4 baskets, 10 records; item 'bread' -> 2 whole baskets, 5 records."""
        o = self.analytics.overview(BasketFilter(year=2015))
        self.assertEqual((o["total_baskets"], o["total_observed_records"]), (4, 10))
        bread = self.analytics.overview(BasketFilter(item_name="bread"))
        self.assertEqual((bread["total_baskets"], bread["total_observed_records"]), (2, 5))
        empty = self.analytics.overview(BasketFilter(member_id=999))
        self.assertEqual(empty["total_baskets"], 0)
        self.assertEqual(empty["average_basket_size"], 0.0)

    def test_sql_pairs_match_expectations(self) -> None:
        """ANA-11 SQL self-join pair counts. Expected: bread+milk 2, eggs+milk 2, butter+eggs 1, butter+milk 1; no self-pairs."""
        pairs = self.analytics.item_pairs_sql(top_n=None)
        result = {
            (a, b): c for a, b, c in zip(pairs["item_a"], pairs["item_b"], pairs["cooccurrence_baskets"])
        }
        self.assertEqual(
            result, {("bread", "milk"): 2, ("eggs", "milk"): 2, ("butter", "eggs"): 1, ("butter", "milk"): 1}
        )

    def test_largest_baskets(self) -> None:
        """ANA-12 Largest baskets with their items; equal sizes are ordered by distinct items. Expected: B3-20150210 (size 3, 3 items) then B1-20150105 (size 3, 'bread x2')."""
        largest = self.analytics.largest_baskets(top_n=2)
        self.assertEqual(list(largest["basket_id"]), ["B3-20150210", "B1-20150105"])
        self.assertEqual(list(largest["basket_size"]), [3, 3])
        self.assertIn("bread x2", largest.iloc[1]["items"])

    def test_statistics_follow_crud(self) -> None:
        """ANA-13 Statistics update after CRUD changes. Expected: after deleting B3-20150210 -> 4 baskets, 8 records, 3 items."""
        self.repo.delete_basket("B3-20150210")
        o = self.analytics.overview()
        self.assertEqual((o["total_baskets"], o["total_observed_records"], o["unique_items"]), (4, 8, 3))


if __name__ == "__main__":
    unittest.main()
