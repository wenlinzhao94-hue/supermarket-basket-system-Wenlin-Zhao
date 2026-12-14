"""Automated Streamlit interface tests using ``streamlit.testing.v1.AppTest``.

AppTest runs ``app.py`` headlessly (no browser). Each test points the app at
a temporary configuration through the SUPERMARKET_CONFIG environment variable,
so the real database is never used.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path

try:
    from streamlit.testing.v1 import AppTest
except ImportError as error:  # reported by unittest as skipped, never as passed
    raise unittest.SkipTest(f"Streamlit is not installed ({error}); interface tests not run.") from error

from src.app_config import AppConfig
from src.basket_repository import BasketRepository
from src.database_manager import DatabaseManager
from tests.helpers import PROJECT_ROOT, SMALL_CSV, write_temp_config

APP_FILE = str(PROJECT_ROOT / "app.py")


class InterfaceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="sbs_ui_"))
        csv_path = self.temp_dir / "data" / "ui.csv"
        csv_path.parent.mkdir(parents=True)
        csv_path.write_text(SMALL_CSV, encoding="utf-8")
        self.config_path = write_temp_config(self.temp_dir, csv_path)
        self._old = os.environ.get("SUPERMARKET_CONFIG")
        os.environ["SUPERMARKET_CONFIG"] = str(self.config_path)
        self.app = AppTest.from_file(APP_FILE, default_timeout=120)
        self.app.run()

    def tearDown(self) -> None:
        if self._old is None:
            os.environ.pop("SUPERMARKET_CONFIG", None)
        else:
            os.environ["SUPERMARKET_CONFIG"] = self._old
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def repository(self) -> BasketRepository:
        config = AppConfig.load(self.config_path)
        return BasketRepository(DatabaseManager(config.database_path, config.schema_path))

    def go(self, page: str) -> None:
        self.app.sidebar.radio(key="page").set_value(page).run()

    def test_all_pages_render(self) -> None:
        """UI-01 Every page opens without an exception after the first-run import. Expected: 8 pages, 0 exceptions, 0 error boxes."""
        pages = self.app.sidebar.radio(key="page").options
        self.assertEqual(len(pages), 8)
        for page in pages:
            with self.subTest(page=page):
                self.go(page)
                self.assertEqual(len(self.app.exception), 0, [e.value for e in self.app.exception])
                self.assertEqual(len(self.app.error), 0, [e.value for e in self.app.error])

    def test_dashboard_metrics(self) -> None:
        """UI-02 Dashboard shows computed metrics. Expected: 'Total baskets' metric = 5 and 'Total observed records' = 11."""
        metrics = {m.label: m.value for m in self.app.metric}
        self.assertEqual(metrics["Total baskets"], "5")
        self.assertEqual(metrics["Total observed records"], "11")

    def test_rerun_does_not_reimport(self) -> None:
        """UI-03 Re-running the script does not re-import or change data. Expected: data_version and import count unchanged after 3 reruns."""
        repo = self.repository()
        version = repo.data_version()
        for _ in range(3):
            self.app.run()
        self.assertEqual(repo.data_version(), version)
        self.assertEqual(repo.db.table_counts()["import_history"], 1)

    def test_filter_and_reset(self) -> None:
        """UI-04 Applying a filter changes the scope; Reset Filters restores it. Expected: member 1 -> 2 baskets; reset -> 5 baskets."""
        self.app.sidebar.text_input[0].set_value("1")
        self.app.sidebar.button[0].click().run()  # "Apply filters" (form submit)
        metrics = {m.label: m.value for m in self.app.metric}
        self.assertEqual(metrics["Total baskets"], "2")
        reset = [b for b in self.app.sidebar.button if b.label == "Reset filters"][0]
        reset.click().run()
        metrics = {m.label: m.value for m in self.app.metric}
        self.assertEqual(metrics["Total baskets"], "5")

    def test_invalid_filter_shows_error(self) -> None:
        """UI-05 An invalid member number in the filter shows an English error and keeps the old scope. Expected: error text 'digits only'."""
        self.app.sidebar.text_input[0].set_value("abc")
        self.app.sidebar.button[0].click().run()
        self.assertTrue(any("digits only" in e.value for e in self.app.error))
        self.assertEqual({m.label: m.value for m in self.app.metric}["Total baskets"], "5")

    def test_crud_create_member_through_form(self) -> None:
        """UI-06 The Create member form writes to SQLite once; a second submit reports a duplicate. Expected: member 4321 exists; error 'already exists'."""
        self.go("CRUD Operations")
        member_input = [t for t in self.app.text_input if t.label == "New member number"][0]
        member_input.set_value("4321")
        [b for b in self.app.button if b.label == "Create member"][0].click().run()
        self.assertTrue(any("4321" in s.value for s in self.app.success))
        self.assertTrue(self.repository().member_exists(4321))
        member_input = [t for t in self.app.text_input if t.label == "New member number"][0]
        member_input.set_value("4321")
        [b for b in self.app.button if b.label == "Create member"][0].click().run()
        self.assertTrue(any("already exists" in e.value for e in self.app.error))

    def test_delete_requires_confirmation(self) -> None:
        """UI-07 'Delete basket' is disabled until the confirmation box is ticked. Expected: disabled first; after ticking and clicking the basket is gone."""
        self.go("CRUD Operations")
        basket_input = [t for t in self.app.text_input if t.key == "del_basket"][0]
        basket_input.set_value("B3-20150210").run()
        delete_button = [b for b in self.app.button if b.label == "Delete basket"][0]
        self.assertTrue(delete_button.disabled)
        [c for c in self.app.checkbox if c.key == "db_confirm"][0].check().run()
        [b for b in self.app.button if b.label == "Delete basket"][0].click().run()
        self.assertFalse(self.repository().basket_exists("B3-20150210"))

    def test_sql_page_blocks_writes(self) -> None:
        """UI-08 The custom SQL box refuses a DELETE statement. Expected: an error message and the members table unchanged (3 rows)."""
        self.go("Database and SQL Queries")
        self.app.text_area[0].set_value("DELETE FROM members")
        [b for b in self.app.button if b.label == "Run read-only query"][0].click().run()
        self.assertTrue(len(self.app.error) >= 1)
        self.assertEqual(self.repository().db.table_counts()["members"], 3)


if __name__ == "__main__":
    unittest.main()
