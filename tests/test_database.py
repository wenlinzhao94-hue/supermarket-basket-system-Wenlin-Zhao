"""Tests for DatabaseManager and BasketRepository (schema, import, CRUD, SQL safety)."""

from __future__ import annotations

import sqlite3
import unittest

from src.app_config import AppConfig
from src.basket_repository import (
    BasketConflictError,
    DuplicateRecordError,
    RecordNotFoundError,
)
from src.database_manager import DatabaseError
from src.query_filters import MATCHING_ITEMS, BasketFilter
from src.system_services import SystemServices
from src.validators import ValidationError
from tests.helpers import TempSystemTestCase


class SchemaTests(TempSystemTestCase):
    def test_tables_created(self) -> None:
        """DB-01 The schema creates all tables and the two extra indexes. Expected: 6 tables; idx_transactions_date and idx_basket_items_item."""
        self.assertEqual(
            set(self.db.list_tables()) - {"sqlite_sequence"},
            {"members", "items", "transactions", "basket_items", "import_history", "app_metadata"},
        )
        self.assertEqual(self.db.list_indexes(), ["idx_basket_items_item", "idx_transactions_date"])

    def test_foreign_keys_enabled(self) -> None:
        """DB-02 Every connection enforces foreign keys. Expected: PRAGMA foreign_keys = 1 and integrity 'ok'."""
        report = self.db.integrity_report()
        self.assertTrue(report["foreign_keys_enabled"])
        self.assertEqual(report["integrity_check"], "ok")
        self.assertEqual(report["foreign_key_violations"], 0)

    def test_constraints_reject_bad_rows(self) -> None:
        """DB-03 PK, FK, UNIQUE, NOT NULL and CHECK constraints reject invalid rows. Expected: sqlite3.IntegrityError for each of 7 bad inserts."""
        bad_statements = [
            ("INSERT INTO members (member_id) VALUES (1);", ()),  # duplicate PK
            ("INSERT INTO members (member_id) VALUES (0);", ()),  # CHECK > 0
            ("INSERT INTO items (item_name) VALUES ('milk');", ()),  # UNIQUE
            ("INSERT INTO items (item_name) VALUES (NULL);", ()),  # NOT NULL
            ("INSERT INTO transactions VALUES ('B999-20150101', 999, '2015-01-01');", ()),  # FK member
            ("INSERT INTO transactions VALUES ('B1-20150132', 1, '2015-01-32');", ()),  # invalid date
            ("INSERT INTO basket_items VALUES ('B1-20150105', 1, 0);", ()),  # observed_count > 0
        ]
        for sql, params in bad_statements:
            with self.subTest(sql=sql):
                with self.db.connect() as connection:
                    with self.assertRaises(sqlite3.IntegrityError):
                        connection.execute(sql, params)

    def test_basket_id_must_match_member_and_date(self) -> None:
        """DB-04 A transaction_id that does not match its member/date is refused. Expected: IntegrityError."""
        with self.db.connect() as connection:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("INSERT INTO transactions VALUES ('B2-20150105', 1, '2015-01-06');")

    def test_unique_member_date(self) -> None:
        """DB-05 Only one basket per member per date. Expected: IntegrityError on a second (member 1, 2015-01-05) basket."""
        with self.db.connect() as connection:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("INSERT INTO transactions VALUES ('B1-20150105', 1, '2015-01-05');")


class ImportTests(TempSystemTestCase):
    def test_import_counts(self) -> None:
        """DB-06 The small dataset is imported correctly. Expected: 3 members, 4 items, 5 baskets, 10 basket-item rows, 11 observed records."""
        counts = self.db.table_counts()
        self.assertEqual(
            (counts["members"], counts["items"], counts["transactions"], counts["basket_items"]),
            (3, 4, 5, 10),
        )
        self.assertEqual(self.db.fetch_scalar("SELECT SUM(observed_count) FROM basket_items;"), 11)

    def test_reimport_is_idempotent(self) -> None:
        """DB-07 Importing the same data again does not add rows. Expected: identical table counts and statistics."""
        before = (self.db.table_counts(), self.analytics.overview())
        prepared = self.services.prepare_from_path(self.csv_path, "preserve")
        self.assertTrue(self.services.is_same_as_last_import(prepared))
        self.services.import_prepared(prepared, make_backup=True)
        after = (self.db.table_counts(), self.analytics.overview())
        self.assertEqual(before[0]["basket_items"], after[0]["basket_items"])
        self.assertEqual(before[1], after[1])
        self.assertEqual(after[0]["import_history"], 2)
        self.assertTrue(any(self.services.config.backups_dir.glob("*.db")), "backup file should exist")

    def test_failed_import_rolls_back(self) -> None:
        """DB-08 An import that fails half-way leaves the old data in place. Expected: DatabaseError and unchanged counts."""
        before = self.db.table_counts()
        prepared = self.services.prepare_from_path(self.csv_path, "preserve")
        broken = prepared.result.basket_items.copy()
        broken.loc[0, "observed_count"] = -1  # violates CHECK (observed_count > 0)
        prepared.result.basket_items = broken
        with self.assertRaises(DatabaseError):
            self.repo.import_cleaned_data(prepared.result, "broken.csv", "x")
        self.assertEqual(self.db.table_counts(), before)

    def test_mode_switch_replaces_not_adds(self) -> None:
        """DB-09 Switching to remove-duplicates mode replaces the data. Expected: 10 observed records (one duplicate removed), same 5 baskets."""
        prepared = self.services.prepare_from_path(self.csv_path, "remove")
        self.services.import_prepared(prepared)
        self.assertEqual(self.analytics.overview()["total_observed_records"], 10)
        self.assertEqual(self.analytics.overview()["total_baskets"], 5)
        self.assertEqual(self.repo.get_metadata("duplicate_mode"), "remove")

    def test_persistence_after_reconnect(self) -> None:
        """DB-10 Changes survive closing and reopening the system. Expected: new basket still present; restart does not re-import."""
        basket = self.repo.create_basket(9, "2015-03-03", "milk", 2, create_member=True)
        self.services.logger.close()
        reopened = SystemServices.build(AppConfig.load(self.config_path))
        message = reopened.initialise(auto_import=True)
        self.assertIn("Existing database", message)
        header, items = reopened.repository.get_basket(basket)
        self.assertEqual(header["member_id"], 9)
        self.assertEqual(int(items.loc[0, "observed_count"]), 2)
        reopened.logger.close()


class CrudTests(TempSystemTestCase):
    def test_create_member_and_item(self) -> None:
        """DB-11 Create a member and an item; duplicates are refused. Expected: success, then DuplicateRecordError twice."""
        self.assertEqual(self.repo.add_member("50"), 50)
        item_id = self.repo.add_item("  Oat  Milk ")
        self.assertEqual(self.repo.get_item_id("oat milk"), item_id)
        with self.assertRaises(DuplicateRecordError):
            self.repo.add_member(50)
        with self.assertRaises(DuplicateRecordError):
            self.repo.add_item("OAT MILK")

    def test_create_basket_and_add_item(self) -> None:
        """DB-12 Create a basket and add an item to it. Expected: basket B1-20150301 with 2 items, size 4."""
        basket = self.repo.create_basket(1, "2015-03-01", "milk", 1)
        self.repo.add_item_to_basket(basket, "bread", "3")
        header, items = self.repo.get_basket(basket)
        self.assertEqual(basket, "B1-20150301")
        self.assertEqual((header["distinct_items"], header["basket_size"]), (2, 4))
        with self.assertRaises(DuplicateRecordError):
            self.repo.add_item_to_basket(basket, "bread", 1)

    def test_create_rejects_bad_input(self) -> None:
        """DB-13 Invalid CRUD input is refused. Expected: unknown member/item, bad date, count 0 and 1.5, existing basket all rejected."""
        with self.assertRaises(RecordNotFoundError):
            self.repo.create_basket(777, "2015-03-01", "milk")
        with self.assertRaises(RecordNotFoundError):
            self.repo.create_basket(1, "2015-03-01", "caviar")
        with self.assertRaises(ValidationError):
            self.repo.create_basket(1, "2015-02-30", "milk")
        with self.assertRaises(ValidationError):
            self.repo.create_basket(1, "2015-03-01", "milk", 0)
        with self.assertRaises(ValidationError):
            self.repo.add_item_to_basket("B1-20150105", "eggs", 1.5)
        with self.assertRaises(DuplicateRecordError):
            self.repo.create_basket(1, "2015-01-05", "eggs")
        with self.assertRaises(RecordNotFoundError):
            self.repo.add_item_to_basket("B404-20150101", "milk", 1)

    def test_update_observed_count(self) -> None:
        """DB-14 Update an observed count. Expected: bread count 5 in B1-20150105; missing item raises RecordNotFoundError."""
        self.repo.update_observed_count("B1-20150105", "Bread", 5)
        _, items = self.repo.get_basket("B1-20150105")
        self.assertEqual(int(items.set_index("item_name").loc["bread", "observed_count"]), 5)
        with self.assertRaises(RecordNotFoundError):
            self.repo.update_observed_count("B1-20150105", "eggs", 2)

    def test_replace_item_only_in_one_basket(self) -> None:
        """DB-15 Replacing an item changes one basket only; the catalogue name is unchanged. Expected: B1 has eggs, B2 still has bread, item 'bread' exists."""
        self.repo.replace_basket_item("B1-20150105", "bread", "eggs")
        _, b1 = self.repo.get_basket("B1-20150105")
        _, b2 = self.repo.get_basket("B2-20150105")
        self.assertIn("eggs", list(b1["item_name"]))
        self.assertNotIn("bread", list(b1["item_name"]))
        self.assertIn("bread", list(b2["item_name"]))
        self.assertIsNotNone(self.repo.get_item_id("bread"))

    def test_replace_item_conflict_and_merge(self) -> None:
        """DB-16 Replacing with an item already in the basket needs merge. Expected: BasketConflictError, then merged count 3 (2 bread + 1 milk)."""
        with self.assertRaises(BasketConflictError):
            self.repo.replace_basket_item("B1-20150105", "bread", "milk")
        self.repo.replace_basket_item("B1-20150105", "bread", "milk", merge_if_present=True)
        _, items = self.repo.get_basket("B1-20150105")
        self.assertEqual(items.set_index("item_name")["observed_count"].to_dict(), {"milk": 3})

    def test_move_basket(self) -> None:
        """DB-17 Change a basket's date; its items move with it (ON UPDATE CASCADE). Expected: new ID B1-20150106 with the same 2 items; old ID gone."""
        new_id = self.repo.move_basket("B1-20150105", 1, "2015-01-06")
        self.assertEqual(new_id, "B1-20150106")
        self.assertFalse(self.repo.basket_exists("B1-20150105"))
        _, items = self.repo.get_basket(new_id)
        self.assertEqual(sorted(items["item_name"]), ["bread", "milk"])
        self.assertEqual(self.db.integrity_report()["foreign_key_violations"], 0)

    def test_move_basket_conflict_and_merge(self) -> None:
        """DB-18 Moving onto an existing member/date is refused unless merged. Expected: BasketConflictError; after merge B1-20150210 has milk 2, eggs 1, bread 2."""
        with self.assertRaises(BasketConflictError):
            self.repo.move_basket("B1-20150105", 1, "2015-02-10")
        self.repo.move_basket("B1-20150105", 1, "2015-02-10", merge_if_conflict=True)
        _, items = self.repo.get_basket("B1-20150210")
        self.assertEqual(
            items.set_index("item_name")["observed_count"].to_dict(), {"bread": 2, "eggs": 1, "milk": 2}
        )
        self.assertFalse(self.repo.basket_exists("B1-20150105"))

    def test_delete_item_and_last_item(self) -> None:
        """DB-19 Deleting an item; deleting the last item also removes the basket. Expected: no empty baskets and no orphan rows."""
        result = self.repo.delete_basket_item("B1-20150105", "bread")
        self.assertFalse(result["basket_deleted"])
        result = self.repo.delete_basket_item("B2-20141231", "eggs")
        self.assertTrue(result["basket_deleted"])
        self.assertFalse(self.repo.basket_exists("B2-20141231"))
        empty = self.db.fetch_scalar(
            "SELECT COUNT(*) FROM transactions t WHERE NOT EXISTS (SELECT 1 FROM basket_items b WHERE b.transaction_id = t.transaction_id);"
        )
        self.assertEqual(empty, 0)

    def test_delete_basket_cascades(self) -> None:
        """DB-20 Deleting a basket removes its items (ON DELETE CASCADE). Expected: 3 item rows removed, 0 orphan basket_items, FK check clean."""
        removed = self.repo.delete_basket("B3-20150210")
        self.assertEqual(removed, 3)
        orphans = self.db.fetch_scalar(
            "SELECT COUNT(*) FROM basket_items b LEFT JOIN transactions t ON t.transaction_id = b.transaction_id WHERE t.transaction_id IS NULL;"
        )
        self.assertEqual(orphans, 0)
        self.assertEqual(self.db.integrity_report()["foreign_key_violations"], 0)
        with self.assertRaises(RecordNotFoundError):
            self.repo.delete_basket("B3-20150210")

    def test_data_version_increases(self) -> None:
        """DB-21 Each write increases data_version (used to refresh caches). Expected: version grows by 1 per write."""
        start = self.repo.data_version()
        self.repo.add_member(60)
        self.repo.update_observed_count("B1-20150105", "milk", 2)
        self.assertEqual(self.repo.data_version(), start + 2)

    def test_transaction_rollback(self) -> None:
        """DB-22 A failure inside a transaction undoes earlier statements. Expected: member 70 is NOT saved."""
        with self.assertRaises(DatabaseError):
            with self.db.transaction() as connection:
                connection.execute("INSERT INTO members (member_id) VALUES (70);")
                connection.execute("INSERT INTO members (member_id) VALUES (70);")  # duplicate -> error
        self.assertFalse(self.repo.member_exists(70))


class SearchAndSafetyTests(TempSystemTestCase):
    def test_combined_filters(self) -> None:
        """DB-23 Member + item + date-range filters combine with AND. Expected: member 1, milk, Jan-Feb 2015 -> 2 baskets, 4 rows (whole baskets)."""
        flt = BasketFilter(member_id=1, item_name="milk", start_date="2015-01-01", end_date="2015-02-28")
        rows = self.repo.search_records(flt)
        self.assertEqual(rows["basket_id"].nunique(), 2)
        self.assertEqual(len(rows), 4)
        only = self.repo.search_records(
            BasketFilter(member_id=1, item_name="milk", item_scope=MATCHING_ITEMS)
        )
        self.assertEqual(list(only["item_name"].unique()), ["milk"])
        self.assertEqual(len(only), 2)

    def test_basket_size_and_month_filters(self) -> None:
        """DB-24 Basket size, month and year filters. Expected: size>=3 -> 2 baskets; month 1 -> 2 baskets; year 2014 -> 1 basket."""
        self.assertEqual(len(self.repo.search_baskets(BasketFilter(min_basket_size=3))), 2)
        self.assertEqual(len(self.repo.search_baskets(BasketFilter(month=1))), 2)
        self.assertEqual(len(self.repo.search_baskets(BasketFilter(year=2014))), 1)
        self.assertEqual(len(self.repo.search_baskets(BasketFilter(specific_date="2015-02-10"))), 2)

    def test_invalid_filters(self) -> None:
        """DB-25 Invalid filter input is rejected. Expected: ValidationError for start > end, month 13, min > max, member 'x'."""
        for flt in (
            BasketFilter(start_date="2015-02-01", end_date="2015-01-01"),
            BasketFilter(month=13),
            BasketFilter(min_basket_size=5, max_basket_size=2),
            BasketFilter(member_id="x"),
        ):
            with self.assertRaises(ValidationError):
                flt.validated()

    def test_no_match_returns_empty(self) -> None:
        """DB-26 A filter with no matches returns an empty table, not an error. Expected: 0 rows."""
        self.assertTrue(self.repo.search_records(BasketFilter(member_id=12345)).empty)

    def test_sql_injection_strings_are_data(self) -> None:
        """DB-27 Malicious strings are treated as plain values by parameterised SQL. Expected: no rows found, tables intact, item stored literally."""
        nasty = "milk'; DROP TABLE items; --"
        self.assertTrue(self.repo.search_item_names(nasty).empty)
        self.assertTrue(self.repo.search_records(BasketFilter(item_name=nasty)).empty)
        self.repo.add_item("Robert'); DELETE FROM members;--")
        self.assertIn("items", self.db.list_tables())
        self.assertEqual(self.db.table_counts()["members"], 3)
        self.assertIsNotNone(self.repo.get_item_id("robert'); delete from members;--"))
        self.assertEqual(len(self.repo.search_item_names("%")), 0, "'%' must be matched literally")

    def test_read_only_query_guard(self) -> None:
        """DB-28 User SQL is read-only. Expected: SELECT works; INSERT, DELETE, DROP, PRAGMA and two statements are refused; data unchanged."""
        frame = self.db.run_read_only_query("SELECT COUNT(*) AS n FROM members")
        self.assertEqual(int(frame.loc[0, "n"]), 3)
        for sql in (
            "INSERT INTO members VALUES (99)",
            "DELETE FROM members",
            "DROP TABLE items",
            "PRAGMA foreign_keys = OFF",
            "SELECT 1; DELETE FROM members",
            "WITH x AS (SELECT 1) DELETE FROM members",
            "",
        ):
            with self.subTest(sql=sql):
                with self.assertRaises(DatabaseError):
                    self.db.run_read_only_query(sql)
        self.assertEqual(self.db.table_counts()["members"], 3)

    def test_read_only_connection_blocks_writes(self) -> None:
        """DB-29 The read-only connection itself refuses writes (mode=ro, query_only and authorizer). Expected: sqlite3.DatabaseError (OperationalError or 'not authorized'); data unchanged."""
        with self.db.connect_read_only() as connection:
            with self.assertRaises(sqlite3.DatabaseError):
                connection.execute("DELETE FROM members;")
        self.assertEqual(self.db.table_counts()["members"], 3)

    def test_example_queries_run(self) -> None:
        """DB-30 Every predefined read-only query in example_queries.sql runs. Expected: 14 read-only queries, each returns a DataFrame."""
        queries = self.db.load_named_queries(self.services.config.example_queries_path)
        read_only = [q for q in queries if q["read_only"]]
        self.assertEqual(len(read_only), 14)
        for query in read_only:
            with self.subTest(query=query["name"]):
                self.db.run_read_only_query(query["sql"])


if __name__ == "__main__":
    unittest.main()
