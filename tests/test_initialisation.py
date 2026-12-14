"""Startup and initialisation state (regression tests for the 're-import after delete-all' problem).

Before the fix, ``SystemServices.initialise`` re-imported the default CSV
whenever the database had no basket items. Deleting every basket and
restarting therefore silently restored the original data. The database now
keeps a persistent initialisation state.
"""

from __future__ import annotations

import unittest

from src.app_config import AppConfig
from src.system_services import (
    STATE_EMPTY,
    STATE_EMPTY_BY_USER,
    STATE_EXISTING,
    STATE_FIRST_IMPORT,
    STATE_IMPORT_FAILED,
    STATE_NO_SOURCE,
    SystemServices,
)
from tests.helpers import TempSystemTestCase


class InitialisationTests(TempSystemTestCase):
    import_data = False

    def restart(self) -> tuple[SystemServices, str]:
        """Simulate an application restart: new service objects, same files."""
        self.services.logger.close()
        self.services = SystemServices.build(AppConfig.load(self.config_path))
        self.repo = self.services.repository
        self.db = self.services.database
        message = self.services.initialise(auto_import=True)
        return self.services, message

    def delete_all_baskets(self) -> None:
        for basket in self.repo.search_baskets().basket_id:
            self.repo.delete_basket(basket)

    def test_first_start_imports_once(self) -> None:
        """INIT-01 First start on a new database imports the default CSV once. Expected: state first_run_import, 5 baskets, initialised flag set; a second start keeps the data (state existing_data)."""
        message = self.services.initialise(auto_import=True)
        self.assertEqual(self.services.startup_state, STATE_FIRST_IMPORT)
        self.assertIn("First run", message)
        self.assertTrue(self.services.repository.is_initialised())
        self.assertEqual(self.services.analytics.overview()["total_baskets"], 5)
        services, _ = self.restart()
        self.assertEqual(services.startup_state, STATE_EXISTING)
        self.assertEqual(len(services.repository.search_records().index), 10)  # aggregated rows unchanged
        self.assertEqual(services.database.table_counts()["import_history"], 1)

    def test_delete_all_then_restart_stays_empty(self) -> None:
        """INIT-02 After the user deletes every basket, a restart does NOT re-import. Expected: state empty_after_user_deletion, 0 baskets, import_history still 1 row, message explains why."""
        self.services.initialise(auto_import=True)
        self.delete_all_baskets()
        self.assertFalse(self.repo.is_populated())
        services, message = self.restart()
        self.assertEqual(services.startup_state, STATE_EMPTY_BY_USER)
        self.assertFalse(services.repository.is_populated())
        self.assertEqual(services.database.table_counts()["transactions"], 0)
        self.assertEqual(services.database.table_counts()["import_history"], 1)
        self.assertIn("not re-imported automatically", message)
        # A second restart gives the same result.
        services, _ = self.restart()
        self.assertEqual(services.startup_state, STATE_EMPTY_BY_USER)
        self.assertEqual(services.database.table_counts()["transactions"], 0)

    def test_empty_database_statistics_do_not_crash(self) -> None:
        """INIT-03 Analytics, graph and matrix work on an empty (deleted-all) database. Expected: zero totals, empty tables, empty graph, no exception."""
        self.services.initialise(auto_import=True)
        self.delete_all_baskets()
        overview = self.services.analytics.overview()
        self.assertEqual(overview["total_baskets"], 0)
        self.assertTrue(self.services.analytics.item_popularity().empty)
        self.assertTrue(self.services.analytics.monthly_activity().empty)
        graph = self.services.algorithms.build_from_database().graph
        self.assertEqual(graph.number_of_edges(), 0)
        self.assertEqual(self.services.algorithms.binary_matrix().shape[0], 0)
        result = self.services.algorithms.recommend(graph, "milk", 5)
        self.assertTrue(result.table.empty)

    def test_manual_reimport_after_delete_all(self) -> None:
        """INIT-04 A manual import (Data Management) after delete-all restores the data and keeps it after restart. Expected: 5 baskets, import_history 2 rows, version increased, state existing_data."""
        self.services.initialise(auto_import=True)
        self.delete_all_baskets()
        version_before = self.repo.data_version()
        prepared = self.services.prepare_from_path(self.csv_path, "preserve")
        self.services.import_prepared(prepared, make_backup=True)
        self.assertEqual(self.services.analytics.overview()["total_baskets"], 5)
        self.assertGreater(self.repo.data_version(), version_before)
        services, _ = self.restart()
        self.assertEqual(services.startup_state, STATE_EXISTING)
        self.assertEqual(services.database.table_counts()["import_history"], 2)

    def test_failed_first_import_is_rolled_back(self) -> None:
        """INIT-05 A first-run import that fails leaves the database empty and NOT initialised, and reports an English message. Expected: state first_run_import_failed, 0 rows, no import_history, retry succeeds after the file is fixed."""
        original = self.csv_path.read_text(encoding="utf-8")
        self.csv_path.write_text("wrong,columns\n1,2\n", encoding="utf-8")
        message = self.services.initialise(auto_import=True)
        self.assertEqual(self.services.startup_state, STATE_IMPORT_FAILED)
        self.assertIn("failed", message)
        self.assertFalse(self.repo.is_initialised())
        self.assertEqual(self.db.table_counts()["import_history"], 0)
        self.assertEqual(self.db.table_counts()["basket_items"], 0)
        self.csv_path.write_text(original, encoding="utf-8")
        services, _ = self.restart()
        self.assertEqual(services.startup_state, STATE_FIRST_IMPORT)
        self.assertEqual(services.analytics.overview()["total_baskets"], 5)

    def test_failure_inside_import_transaction_rolls_back(self) -> None:
        """INIT-06 An error during the import transaction (observed_count over the limit) stores nothing and leaves the database uninitialised. Expected: ValidationError at startup is reported, all tables empty, data_version 0."""
        rows = "Member_number,Date,itemDescription\n" + "1,05-01-2015,milk\n" * 1001 + "1,05-01-2015,bread\n"
        self.csv_path.write_text(rows, encoding="utf-8")
        message = self.services.initialise(auto_import=True)
        self.assertEqual(self.services.startup_state, STATE_IMPORT_FAILED)
        self.assertIn("1000", message)
        self.assertFalse(self.repo.is_initialised())
        self.assertEqual(sum(self.db.table_counts().values()), 1)  # only app_metadata 'data_version'
        self.assertEqual(self.repo.data_version(), 0)

    def test_missing_csv_and_no_auto_import(self) -> None:
        """INIT-07 Missing default CSV and auto_import=False are reported, nothing is created. Expected: states default_csv_missing and empty_no_auto_import, not initialised."""
        self.assertEqual(self.services.initialise(auto_import=False), "Database is empty.")
        self.assertEqual(self.services.startup_state, STATE_EMPTY)
        self.csv_path.unlink()
        self.services.initialise(auto_import=True)
        self.assertEqual(self.services.startup_state, STATE_NO_SOURCE)
        self.assertFalse(self.repo.is_initialised())

    def test_legacy_database_with_import_history_counts_as_initialised(self) -> None:
        """INIT-08 A database made by the previous version (import_history row, no 'initialised' flag) is treated as initialised. Expected: after delete-all and removing the flag, restart still does not re-import."""
        self.services.initialise(auto_import=True)
        self.delete_all_baskets()
        with self.db.transaction() as connection:
            connection.execute("DELETE FROM app_metadata WHERE meta_key = 'initialised';")
        services, _ = self.restart()
        self.assertEqual(services.startup_state, STATE_EMPTY_BY_USER)
        self.assertFalse(services.repository.is_populated())


if __name__ == "__main__":
    unittest.main()
