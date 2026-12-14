"""Tests for DataCleaner and the shared validators."""

from __future__ import annotations

import unittest
from datetime import date

from src.data_cleaner import DataCleaner
from src.validators import (
    ValidationError,
    make_basket_id,
    normalise_item_name,
    parse_source_date,
    validate_member_number,
    validate_observed_count,
)
from tests.helpers import clean


class DateTests(unittest.TestCase):
    def test_dd_mm_yyyy_conversion(self) -> None:
        """CLEAN-01 DD-MM-YYYY dates become ISO dates. Expected: '21-07-2015' -> '2015-07-21'."""
        result = clean([(1808, "21-07-2015", "tropical fruit")])
        self.assertEqual(result.valid_records.loc[0, "transaction_date"], "2015-07-21")

    def test_ambiguous_date(self) -> None:
        """CLEAN-02 Ambiguous day/month values use the explicit format. Expected: '03-04-2015' is 3 April 2015 (not 4 March)."""
        self.assertEqual(parse_source_date("03-04-2015"), date(2015, 4, 3))
        result = clean([(1, "03-04-2015", "milk")])
        self.assertEqual(result.valid_records.loc[0, "transaction_date"], "2015-04-03")

    def test_invalid_dates_rejected(self) -> None:
        """CLEAN-03 Impossible or wrongly formatted dates are rejected with a reason. Expected: 4 rejected, invalid_dates = 4, 1 valid."""
        result = clean(
            [
                (1, "31-02-2015", "milk"),
                (1, "2015-01-05", "milk"),
                (1, "13-13-2015", "milk"),
                (1, "hello", "milk"),
                (1, "01-01-2015", "milk"),
            ]
        )
        self.assertEqual(result.report["invalid_dates"], 4)
        self.assertEqual(len(result.rejected_records), 4)
        self.assertEqual(len(result.valid_records), 1)
        self.assertTrue(result.rejected_records["rejection_reason"].str.contains("Invalid date").all())


class MissingValueTests(unittest.TestCase):
    def test_missing_values(self) -> None:
        """CLEAN-04 Null, empty and whitespace-only values are detected and rejected, never filled in. Expected: 4 rejected, missing_values = 4."""
        result = clean(
            [
                (None, "01-01-2015", "milk"),
                (1, "", "milk"),
                (1, "01-01-2015", "   "),
                (1, "01-01-2015", None),
                (2, "01-01-2015", "bread"),
            ]
        )
        self.assertEqual(result.report["missing_values"], 4)
        self.assertEqual(result.report["rejected_records"], 4)
        self.assertEqual(result.report["missing_item_names"], 2)
        self.assertEqual(list(result.valid_records["item_name"]), ["bread"])

    def test_invalid_member_numbers(self) -> None:
        """CLEAN-05 Non-numeric, negative, decimal and zero member numbers are rejected. Expected: invalid_member_numbers = 4."""
        result = clean(
            [
                ("abc", "01-01-2015", "milk"),
                ("-5", "01-01-2015", "milk"),
                ("3.5", "01-01-2015", "milk"),
                ("0", "01-01-2015", "milk"),
                (" 42 ", "01-01-2015", "milk"),
            ]
        )
        self.assertEqual(result.report["invalid_member_numbers"], 4)
        self.assertEqual(int(result.valid_records.loc[0, "member_id"]), 42)

    def test_multiple_reasons(self) -> None:
        """CLEAN-06 A row with several problems lists every reason. Expected: reason mentions member, date and item."""
        result = clean([("x", "99-99-2015", "")])
        reason = result.rejected_records.loc[0, "rejection_reason"]
        for word in ("member", "date", "item"):
            self.assertIn(word, reason.lower())


class NameAndDuplicateTests(unittest.TestCase):
    def test_item_name_standardisation(self) -> None:
        """CLEAN-07 Names are trimmed, single-spaced and lower-cased; slashes and hyphens are kept. Expected: 3 names changed, 3 distinct items."""
        result = clean(
            [
                (1, "01-01-2015", "  Whole   Milk "),
                (2, "01-01-2015", "UHT-milk"),
                (3, "01-01-2015", "rolls/buns"),
                (4, "01-01-2015", "whole milk"),
                (5, "01-01-2015", "Rolls/Buns"),
            ]
        )
        self.assertEqual(
            sorted(result.valid_records["item_name"].unique()), ["rolls/buns", "uht-milk", "whole milk"]
        )
        self.assertEqual(result.report["records_name_standardised"], 3)
        self.assertEqual(result.report["unique_items_before_standardisation"], 5)
        self.assertEqual(result.report["unique_items_after_standardisation"], 3)

    def test_similar_items_not_merged(self) -> None:
        """CLEAN-08 'whole milk' and 'uht-milk' stay different items. Expected: 2 distinct item names."""
        self.assertNotEqual(normalise_item_name("whole milk"), normalise_item_name("UHT-milk"))

    def test_preserve_mode(self) -> None:
        """CLEAN-09 Preserve mode keeps repeated rows and aggregates them. Expected: 3 retained rows, 2 basket items, bread observed_count = 2."""
        rows = [(1, "01-01-2015", "bread"), (1, "01-01-2015", " Bread"), (1, "01-01-2015", "milk")]
        result = clean(rows, "preserve")
        self.assertEqual(result.report["retained_records"], 3)
        self.assertEqual(result.report["exact_duplicate_records"], 1)
        items = result.basket_items.set_index("item_name")["observed_count"].to_dict()
        self.assertEqual(items, {"bread": 2, "milk": 1})

    def test_remove_mode(self) -> None:
        """CLEAN-10 Remove mode drops exact duplicates after standardisation. Expected: 2 retained rows, every observed_count = 1."""
        rows = [(1, "01-01-2015", "bread"), (1, "01-01-2015", " Bread"), (1, "01-01-2015", "milk")]
        result = clean(rows, "remove")
        self.assertEqual(result.report["retained_records"], 2)
        self.assertEqual(result.report["retained_records_if_preserve"], 3)
        self.assertTrue((result.basket_items["observed_count"] == 1).all())

    def test_unknown_mode(self) -> None:
        """CLEAN-11 An unknown duplicate mode is refused. Expected: ValidationError."""
        with self.assertRaises(ValidationError):
            DataCleaner("merge")


class BasketIdTests(unittest.TestCase):
    def test_basket_id_creation(self) -> None:
        """CLEAN-12 Basket IDs are built from member and ISO date. Expected: 'B1808-20150721', identical when rebuilt."""
        result = clean([(1808, "21-07-2015", "milk")])
        self.assertEqual(result.valid_records.loc[0, "basket_id"], "B1808-20150721")
        self.assertEqual(make_basket_id(1808, "2015-07-21"), "B1808-20150721")

    def test_same_member_different_dates(self) -> None:
        """CLEAN-13 One member on two dates gives two baskets; two members on one date also give two baskets. Expected: 4 different basket IDs."""
        result = clean(
            [
                (1, "01-01-2015", "milk"),
                (1, "02-01-2015", "milk"),
                (2, "01-01-2015", "milk"),
                (2, "02-01-2015", "milk"),
            ]
        )
        self.assertEqual(result.report["unique_baskets"], 4)

    def test_same_member_same_day_grouped(self) -> None:
        """CLEAN-14 All items of one member on one day form one basket. Expected: 1 basket with 3 items."""
        result = clean([(7, "05-05-2015", "a"), (7, "05-05-2015", "b"), (7, "05-05-2015", "c")])
        self.assertEqual(result.report["unique_baskets"], 1)
        self.assertEqual(len(result.basket_items), 3)


class ValidatorTests(unittest.TestCase):
    def test_observed_count_rules(self) -> None:
        """VAL-01 observed_count must be a positive whole number. Expected: 0, -1, 2.5, 'abc', True rejected; '3' and 4.0 accepted."""
        for bad in (0, -1, 2.5, "abc", "", None, True, "1.5"):
            with self.assertRaises(ValidationError, msg=repr(bad)):
                validate_observed_count(bad)
        self.assertEqual(validate_observed_count("3"), 3)
        self.assertEqual(validate_observed_count(4.0), 4)

    def test_member_rules(self) -> None:
        """VAL-02 Member numbers: digits only and > 0. Expected: SQL-like text rejected; '0012' -> 12."""
        with self.assertRaises(ValidationError):
            validate_member_number("1; DROP TABLE members")
        self.assertEqual(validate_member_number("0012"), 12)


if __name__ == "__main__":
    unittest.main()
