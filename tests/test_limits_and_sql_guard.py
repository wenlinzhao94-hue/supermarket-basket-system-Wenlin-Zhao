"""Regression tests: member-number range, observed_count merge limit and the read-only SQL guard."""

from __future__ import annotations

import sqlite3
import unittest

from src.basket_repository import BasketConflictError
from src.database_manager import DatabaseError, DatabaseManager
from src.validators import (
    MAX_MEMBER_NUMBER,
    MAX_OBSERVED_COUNT,
    ValidationError,
    validate_member_number,
    validate_observed_count,
)
from tests.helpers import TempSystemTestCase, clean


class MemberNumberRangeTests(unittest.TestCase):
    def test_member_number_boundaries(self) -> None:
        """VAL-03 Member numbers 1 and 9223372036854775807 are accepted exactly; 0, max+1 and longer values are rejected. Expected: exact int values, ValidationError otherwise."""
        self.assertEqual(MAX_MEMBER_NUMBER, 2**63 - 1)
        self.assertEqual(validate_member_number("1"), 1)
        self.assertEqual(validate_member_number("9223372036854775807"), 9223372036854775807)
        self.assertEqual(validate_member_number(9223372036854775807), 9223372036854775807)
        self.assertEqual(validate_member_number("0009223372036854775807"), 9223372036854775807)
        for bad in ("0", "000", "9223372036854775808", 9223372036854775808, "1" * 30, "9" * 5000, 0, -1):
            with self.subTest(value=str(bad)[:25]):
                with self.assertRaises(ValidationError):
                    validate_member_number(bad)
        with self.assertRaisesRegex(ValidationError, "too large"):
            validate_member_number("9223372036854775808")

    def test_member_number_never_uses_float(self) -> None:
        """VAL-04 Non-integer or float input is rejected instead of rounded. Expected: 1808.0, '1808.0', '1e3', 1.5 and True rejected."""
        for bad in (1808.0, "1808.0", "1e3", 1.5, True, " ", "12 34", "١٢"):
            with self.subTest(value=bad):
                with self.assertRaises(ValidationError):
                    validate_member_number(bad)

    def test_cleaner_keeps_large_member_numbers_exact(self) -> None:
        """CLEAN-15 The cleaner stores the largest valid member number exactly and rejects larger ones (no float precision loss). Expected: 2 valid rows with exact IDs; overflow and float-looking rows rejected with a clear reason."""
        result = clean(
            [
                ("9223372036854775807", "01-01-2015", "milk"),
                ("9007199254740993", "01-01-2015", "milk"),  # 2**53 + 1, not representable as float
                ("9223372036854775808", "01-01-2015", "milk"),
                ("99999999999999999999999", "01-01-2015", "milk"),
                ("1808.0", "01-01-2015", "milk"),
            ]
        )
        members = sorted(int(m) for m in result.valid_records["member_id"])
        self.assertEqual(members, [9007199254740993, 9223372036854775807])
        self.assertEqual(len(result.rejected_records), 3)
        self.assertTrue(all("9223372036854775807" in r for r in result.rejected_records["rejection_reason"]))
        self.assertIn("B9223372036854775807-20150101", set(result.basket_items["basket_id"]))


class MemberNumberDatabaseTests(TempSystemTestCase):
    def test_crud_member_boundaries(self) -> None:
        """DB-31 CRUD accepts the maximum member number and stores it exactly; max+1 is refused before SQL. Expected: stored ID equals 9223372036854775807, basket ID correct, overflow rejected."""
        big = MAX_MEMBER_NUMBER
        self.repo.add_member(str(big))
        basket = self.repo.create_basket(big, "2015-03-01", "milk")
        self.assertEqual(basket, f"B{big}-20150301")
        self.assertEqual(
            self.db.fetch_scalar("SELECT member_id FROM transactions WHERE transaction_id = ?;", (basket,)),
            big,
        )
        with self.assertRaises(ValidationError):
            self.repo.add_member(str(big + 1))
        with self.assertRaises(ValidationError):
            self.repo.create_basket(str(big + 1), "2015-03-01", "milk", create_member=True)

    def test_import_with_maximum_member(self) -> None:
        """DB-32 A CSV row with the maximum member number imports into SQLite without overflow. Expected: member stored exactly, integrity ok."""
        result = clean(
            [(str(MAX_MEMBER_NUMBER), "02-02-2015", "milk"), (str(MAX_MEMBER_NUMBER), "02-02-2015", "eggs")]
        )
        self.repo.import_cleaned_data(result, "big.csv", "x")
        self.assertEqual(self.repo.list_member_ids(), [MAX_MEMBER_NUMBER])
        self.assertEqual(self.db.integrity_report()["integrity_check"], "ok")


class ObservedCountLimitTests(TempSystemTestCase):
    """The limit of 1000 is GLOBAL: it applies to every stored observed_count, including merge results."""

    def count(self, basket: str, item: str) -> int | None:
        return self.db.fetch_scalar(
            "SELECT bi.observed_count FROM basket_items bi JOIN items i ON i.item_id = bi.item_id "
            "WHERE bi.transaction_id = ? AND i.item_name = ?;",
            (basket, item),
        )

    def test_input_limit(self) -> None:
        """DB-33 Input and update values: 1000 accepted, 1001 / 0 / very long digit strings rejected. Expected: ValidationError."""
        self.assertEqual(validate_observed_count(MAX_OBSERVED_COUNT), 1000)
        for bad in (1001, 0, "1001", "9" * 5000, 2.5):
            with self.subTest(value=str(bad)[:10]):
                with self.assertRaises(ValidationError):
                    validate_observed_count(bad)
        self.repo.update_observed_count("B1-20150105", "milk", 1000)
        self.assertEqual(self.count("B1-20150105", "milk"), 1000)

    def test_replace_merge_normal_exact_and_over(self) -> None:
        """DB-34 Item replacement with merge: normal merge adds counts; merge to exactly 1000 allowed; over 1000 refused and rolled back. Expected: 3, then 1000, then ValidationError with both rows unchanged."""
        # B1-20150105: milk 1, bread 2 -> merge bread into milk = 3
        self.repo.replace_basket_item("B1-20150105", "bread", "milk", merge_if_present=True)
        self.assertEqual(self.count("B1-20150105", "milk"), 3)
        self.assertIsNone(self.count("B1-20150105", "bread"))
        # B1-20150210: milk 1, eggs 1 -> make 999 + 1 = 1000 (exactly at the limit)
        self.repo.update_observed_count("B1-20150210", "milk", 999)
        self.repo.replace_basket_item("B1-20150210", "eggs", "milk", merge_if_present=True)
        self.assertEqual(self.count("B1-20150210", "milk"), 1000)
        # B3-20150210: butter, milk, eggs -> 600 + 401 = 1001 (over the limit)
        self.repo.update_observed_count("B3-20150210", "milk", 600)
        self.repo.update_observed_count("B3-20150210", "eggs", 401)
        version = self.repo.data_version()
        with self.assertRaisesRegex(ValidationError, "1001"):
            self.repo.replace_basket_item("B3-20150210", "eggs", "milk", merge_if_present=True)
        self.assertEqual(self.count("B3-20150210", "milk"), 600)
        self.assertEqual(self.count("B3-20150210", "eggs"), 401)
        self.assertEqual(self.repo.data_version(), version)

    def test_move_basket_merge_limit(self) -> None:
        """DB-35 Moving a basket onto an existing basket: merge to 1000 allowed, over 1000 refused and rolled back. Expected: source basket kept unchanged after the refused merge."""
        # B2-20150105 (milk, bread) -> member 1 same date B1-20150105 (milk, bread)
        self.repo.update_observed_count("B2-20150105", "milk", 500)
        self.repo.update_observed_count("B1-20150105", "milk", 501)
        before = self.db.table_counts()
        with self.assertRaisesRegex(ValidationError, "1001"):
            self.repo.move_basket("B2-20150105", 1, "2015-01-05", merge_if_conflict=True)
        self.assertEqual(self.db.table_counts(), before)
        self.assertEqual(self.count("B2-20150105", "milk"), 500)
        self.assertEqual(self.count("B1-20150105", "milk"), 501)
        self.repo.update_observed_count("B1-20150105", "milk", 500)
        self.repo.move_basket("B2-20150105", 1, "2015-01-05", merge_if_conflict=True)
        self.assertEqual(self.count("B1-20150105", "milk"), 1000)
        self.assertEqual(self.count("B1-20150105", "bread"), 3)
        self.assertFalse(self.repo.basket_exists("B2-20150105"))

    def test_merge_without_flag_still_conflicts(self) -> None:
        """DB-36 Without the merge option, conflicts are still refused before the limit check. Expected: BasketConflictError."""
        with self.assertRaises(BasketConflictError):
            self.repo.replace_basket_item("B1-20150105", "bread", "milk")

    def test_schema_enforces_limit(self) -> None:
        """DB-37 The database CHECK constraint also refuses observed_count > 1000 (bypassing Python). Expected: sqlite3.IntegrityError."""
        with self.db.connect() as connection:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute(
                    "UPDATE basket_items SET observed_count = 1001 WHERE transaction_id = 'B1-20150105';"
                )

    def test_import_over_limit_rejected(self) -> None:
        """DB-38 An import whose aggregated observed_count would exceed 1000 is refused with a clear message and the old data kept. Expected: ValidationError, table counts unchanged."""
        before = self.db.table_counts()
        result = clean([("7", "01-01-2015", "milk")] * 1001)
        with self.assertRaisesRegex(ValidationError, "limit of 1000"):
            self.repo.import_cleaned_data(result, "big.csv", "x")
        self.assertEqual(self.db.table_counts(), before)


class ReadOnlySqlTests(TempSystemTestCase):
    def test_strings_with_keywords_and_symbols_are_allowed(self) -> None:
        """DB-39 Text inside string literals is not checked or changed. Expected: 'create', 'A;B', 'A/*B*/C', 'it''s -- x' returned exactly."""
        cases = {
            "SELECT 'create' AS v": "create",
            "SELECT 'A;B' AS v": "A;B",
            "SELECT 'A/*B*/C' AS v": "A/*B*/C",
            "SELECT 'it''s -- x' AS v;": "it's -- x",
            "SELECT \"item_name\" AS v FROM items WHERE item_name = 'drop' UNION SELECT 'DELETE'": "DELETE",
        }
        for sql, expected in cases.items():
            with self.subTest(sql=sql):
                self.assertEqual(DatabaseManager.validate_read_only_sql(sql), sql.strip())
                self.assertEqual(self.db.run_read_only_query(sql).iloc[0, 0], expected)

    def test_legal_read_only_queries(self) -> None:
        """DB-40 Normal SELECT and WITH queries, comments and one trailing semicolon are allowed. Expected: correct counts."""
        self.assertEqual(int(self.db.run_read_only_query("SELECT COUNT(*) FROM items;").iloc[0, 0]), 4)
        sql = "-- comment\nWITH t AS (SELECT * FROM transactions) /* note */ SELECT COUNT(*) FROM t"
        self.assertEqual(int(self.db.run_read_only_query(sql).iloc[0, 0]), 5)
        self.assertEqual(self.db.run_read_only_query("SELECT replace('a-b', '-', '') AS v").iloc[0, 0], "ab")

    def test_writes_and_multiple_statements_rejected(self) -> None:
        """DB-41 Writes, schema changes, ATTACH, PRAGMA, REPLACE INTO and multiple statements are refused. Expected: DatabaseError and data unchanged."""
        before = self.db.table_counts()
        for sql in (
            "INSERT INTO items (item_name) VALUES ('x')",
            "UPDATE items SET item_name = 'x'",
            "DELETE FROM basket_items",
            "DROP TABLE items",
            "ALTER TABLE items ADD COLUMN x",
            "CREATE TABLE x (a)",
            "ATTACH DATABASE 'x.db' AS x",
            "PRAGMA query_only = OFF",
            "SELECT 1; DELETE FROM items",
            "SELECT 'a;b'; SELECT 2",
            "WITH a AS (SELECT 1) REPLACE INTO items VALUES (1, 'x')",
            "WITH a AS (SELECT 1) DELETE FROM items",
            "SELECT 'unterminated",
            "SELECT 1 /* unterminated",
            "",
            "   ;  ",
        ):
            with self.subTest(sql=sql):
                with self.assertRaises(DatabaseError):
                    self.db.run_read_only_query(sql)
        self.assertEqual(self.db.table_counts(), before)

    def test_each_connection_layer_blocks_writes(self) -> None:
        """DB-42 The authorizer alone and query_only alone both refuse writes (defence in depth). Expected: sqlite3.DatabaseError for each layer."""
        from src.database_manager import _read_only_authorizer

        writable = sqlite3.connect(self.db.database_path)
        try:
            writable.set_authorizer(_read_only_authorizer)
            with self.assertRaises(sqlite3.DatabaseError):
                writable.execute("DELETE FROM items;")
            writable.set_authorizer(None)
            writable.execute("PRAGMA query_only = ON;")
            with self.assertRaises(sqlite3.OperationalError):
                writable.execute("DELETE FROM items;")
        finally:
            writable.close()
        self.assertEqual(self.db.table_counts()["items"], 4)


if __name__ == "__main__":
    unittest.main()
