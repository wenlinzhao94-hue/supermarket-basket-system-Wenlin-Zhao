"""Regression tests for session-state results, the empty-database UI and the recommendation page.

Before the fix, ``last_recommendation``, ``ai_matrix`` and ``saved_charts``
were plain session values: after a filter change, a re-import or a CRUD edit
the Export page still showed (and exported) results computed from old data.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path

try:
    import streamlit as st
    from streamlit.testing.v1 import AppTest
except ImportError as error:  # reported by unittest as skipped, never as passed
    raise unittest.SkipTest(f"Streamlit is not installed ({error}); interface tests not run.") from error

from src.app_config import AppConfig
from src.basket_repository import BasketRepository
from src.database_manager import DatabaseManager
from src.user_interface import StoredResult
from tests.helpers import SMALL_CSV, write_temp_config
from tests.test_user_interface import APP_FILE

RECOMMEND_PAGE = "Item Relationships and Recommendations"
EXPORT_PAGE = "Export and Reports"


class StoredResultTests(unittest.TestCase):
    def test_matches_version_filter_and_parameters(self) -> None:
        """STATE-01 A stored result matches only the same data_version, filter key and parameters. Expected: True for identical state, False when any part differs, with an English reason."""
        stored = StoredResult("data", 3, ("f",), ("Scope: all",), ("milk", "lift", 10, 5))
        self.assertTrue(stored.matches(3, ("f",)))
        self.assertTrue(stored.matches(3, ("f",), ("milk", "lift", 10, 5)))
        self.assertFalse(stored.matches(4, ("f",)))
        self.assertFalse(stored.matches(3, ("g",)))
        for changed in (
            ("bread", "lift", 10, 5),
            ("milk", "confidence", 10, 5),
            ("milk", "lift", 5, 5),
            ("milk", "lift", 10, 1),
        ):
            with self.subTest(parameters=changed):
                self.assertFalse(stored.matches(3, ("f",), changed))
        self.assertIn("database changed", stored.stale_reason(4, ("f",)))
        self.assertIn("filters changed", stored.stale_reason(3, ("g",)))
        self.assertEqual(stored.stale_reason(3, ("f",)), "")


class InterfaceStateTests(unittest.TestCase):
    def setUp(self) -> None:
        st.cache_resource.clear()
        st.cache_data.clear()
        self.temp_dir = Path(tempfile.mkdtemp(prefix="sbs_ui_state_"))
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
        st.cache_resource.clear()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    # ----------------------------------------------------------- helpers
    def repository(self) -> BasketRepository:
        config = AppConfig.load(self.config_path)
        return BasketRepository(DatabaseManager(config.database_path, config.schema_path))

    def go(self, page: str) -> None:
        self.app.sidebar.radio(key="page").set_value(page).run()

    def click(self, label: str) -> None:
        [b for b in self.app.button if b.label == label][0].click().run()

    def texts(self, kind: str) -> list[str]:
        return [element.value for element in getattr(self.app, kind)]

    def assert_no_exception(self) -> None:
        self.assertEqual(len(self.app.exception), 0, [e.value for e in self.app.exception])

    def recommend(self, item: str, sort_by: str, top_k: int, minimum: int) -> None:
        [s for s in self.app.selectbox if s.label == "Selected item"][0].set_value(item)
        [s for s in self.app.selectbox if s.label == "Rank by"][0].set_value(sort_by)
        [s for s in self.app.slider if s.label == "Top-K"][0].set_value(top_k)
        [n for n in self.app.number_input if n.label == "Minimum co-occurrence"][0].set_value(minimum)
        self.click("Recommend")

    # -------------------------------------------------------------- tests
    def test_recommendation_state_follows_parameters(self) -> None:
        """UI-09 The stored recommendation is stamped with item, ranking, Top-K and minimum and is replaced when they change. Expected: parameters equal the form values after each run; table/network caption shown."""
        self.go(RECOMMEND_PAGE)
        self.assert_no_exception()
        stored = self.app.session_state["last_recommendation"]
        self.assertIsInstance(stored, StoredResult)
        self.assertEqual(stored.parameters, ("bread", "cooccurrence", 10, 1))
        self.recommend("milk", "lift", 2, 1)
        stored = self.app.session_state["last_recommendation"]
        self.assertEqual(stored.parameters, ("milk", "lift", 2, 1))
        self.assertEqual(len(stored.data), 2)
        self.assertTrue(
            any("exactly the related items listed in the table" in c for c in self.texts("caption"))
        )
        self.assert_no_exception()

    def test_empty_recommendation_shows_message_not_chart(self) -> None:
        """UI-10 A minimum co-occurrence that no pair reaches gives an empty table and an explanation instead of a network chart. Expected: info 'No network is drawn'."""
        self.go(RECOMMEND_PAGE)
        self.recommend("milk", "cooccurrence", 5, 50)
        self.assertTrue(any("No network is drawn" in text for text in self.texts("info")))
        self.assertTrue(self.app.session_state["last_recommendation"].data.empty)
        self.assert_no_exception()

    def test_filter_change_discards_recommendation_on_export(self) -> None:
        """UI-11 Export shows the recommendation with its settings; after a filter change it is discarded and not exported. Expected: settings caption first; then info 'filters changed' and session value None."""
        self.go(RECOMMEND_PAGE)
        self.go(EXPORT_PAGE)
        self.assertTrue(any("Settings: selected item 'bread'" in c for c in self.texts("caption")))
        self.app.sidebar.text_input[0].set_value("1")
        self.app.sidebar.button[0].click().run()  # Apply filters
        self.assertTrue(any("filters changed" in text for text in self.texts("info")))
        self.assertIsNone(self.app.session_state["last_recommendation"])
        self.assertFalse(any("Settings: selected item" in c for c in self.texts("caption")))
        self.assert_no_exception()

    def test_crud_discards_matrix_and_charts(self) -> None:
        """UI-12 A CRUD change (new data_version) discards the stored binary matrix and saved-chart list. Expected: both present before; info 'database changed' after; session values None."""
        self.go(EXPORT_PAGE)
        self.click("Build binary matrix for the current scope")
        self.click("Generate and save all six charts")
        self.assertIsInstance(self.app.session_state["ai_matrix"], StoredResult)
        self.assertEqual(self.app.session_state["ai_matrix"].data.shape, (5, 4))
        self.assertIsInstance(self.app.session_state["saved_charts"], StoredResult)
        self.repository().add_member(9876)  # CRUD write outside this page -> data_version + 1
        self.app.run()
        self.assertTrue(any("database changed" in text for text in self.texts("info")))
        self.assertIsNone(self.app.session_state["ai_matrix"])
        self.assertIsNone(self.app.session_state["saved_charts"])
        self.assert_no_exception()

    def test_saved_chart_names_are_timestamped(self) -> None:
        """UI-15 Charts saved from the Export page get a timestamp, so they never overwrite the fixed-name charts written by tools/generate_evidence.py. Expected: six files named <base>_YYYYMMDD_HHMMSS.png; no file with a bare evidence name such as 01_top_items.png."""
        import re

        self.go(EXPORT_PAGE)
        self.click("Generate and save all six charts")
        saved = self.app.session_state["saved_charts"].data
        self.assertEqual(len(saved), 6)
        for path in saved:
            self.assertRegex(path.name, r"^0[1-6]_[a-z_]+_\d{8}_\d{6}\.png$")
            self.assertTrue(path.exists())
        self.assertFalse(any(re.fullmatch(r"0[1-6]_[a-z_]+\.png", path.name) for path in saved))
        self.assert_no_exception()

    def test_reimport_discards_results(self) -> None:
        """UI-13 A re-import discards a stored recommendation. Expected: info 'database changed' on Export and no recommendation shown."""
        self.go(RECOMMEND_PAGE)
        config = AppConfig.load(self.config_path)
        from src.system_services import SystemServices

        services = SystemServices.build(config)
        services.import_prepared(services.prepare_from_path(config.default_csv, "remove"), make_backup=False)
        services.logger.close()
        self.go(EXPORT_PAGE)
        self.assertTrue(any("database changed" in text for text in self.texts("info")))
        self.assertIsNone(self.app.session_state["last_recommendation"])

    def test_empty_database_after_delete_all_and_restart(self) -> None:
        """UI-14 After deleting every basket the pages show English warnings, never crash, and a restart does not re-import. Expected: 'all baskets have been deleted' warning; 0 exceptions on all 8 pages; still 0 baskets after restart."""
        repo = self.repository()
        for basket in repo.search_baskets().basket_id:
            repo.delete_basket(basket)
        self.app.run()
        self.assertTrue(any("all baskets have been deleted" in w for w in self.texts("warning")))
        for page in self.app.sidebar.radio(key="page").options:
            with self.subTest(page=page):
                self.go(page)
                self.assert_no_exception()
        st.cache_resource.clear()  # simulate a restart of the application
        st.cache_data.clear()
        restarted = AppTest.from_file(APP_FILE, default_timeout=120)
        restarted.run()
        self.assertEqual(len(restarted.exception), 0)
        self.assertFalse(self.repository().is_populated())
        self.assertTrue(any("not re-imported" in c.value for c in restarted.sidebar.caption))


if __name__ == "__main__":
    unittest.main()
