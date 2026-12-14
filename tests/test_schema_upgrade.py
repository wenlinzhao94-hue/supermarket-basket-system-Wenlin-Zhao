"""Regression tests for opening a database created by the earlier schema.

Round 2 added ``observed_count <= 1000`` to the CHECK of basket_items.
``CREATE TABLE IF NOT EXISTS`` does not change an existing table, so a
database created before that change kept the old CHECK. On start-up the
system now detects the old definition and rebuilds the table in one
transaction (backup first, no re-import, no value changed), or leaves it
alone with a warning when stored rows are above the limit.
"""

from __future__ import annotations

import sqlite3
from unittest import mock

from src.database_manager import (
    MIGRATION_DONE,
    MIGRATION_NOT_NEEDED,
    MIGRATION_SKIPPED,
    SCHEMA_CURRENT,
    SCHEMA_LEGACY,
    DatabaseError,
)
from src.system_services import STATE_EXISTING
from tests.helpers import TempSystemTestCase

NEW_CHECK = "AND observed_count > 0 AND observed_count <= 1000"
OLD_CHECK = "AND observed_count > 0"


class SchemaUpgradeTests(TempSystemTestCase):
    """The small test dataset is imported into a database built from the OLD schema text."""

    def setUp(self) -> None:
        super().setUp()
        self.db_path = self.services.config.database_path
        self.make_legacy_table()
        self.repo.update_observed_count("B2-20150105", "milk", 7)  # a user edit that must survive

    def make_legacy_table(self) -> None:
        """Rebuild basket_items with the pre-round-2 CHECK (as an old database has it)."""
        schema = self.services.config.schema_path.read_text(encoding="utf-8")
        self.assertIn(NEW_CHECK, schema)
        create = schema[schema.index("CREATE TABLE IF NOT EXISTS basket_items") :]
        create = create[: create.index("\n);") + 3].replace(NEW_CHECK, OLD_CHECK)
        connection = sqlite3.connect(self.db_path)
        try:
            connection.executescript(
                "BEGIN;"
                "CREATE TABLE old_rows AS SELECT * FROM basket_items;"
                "DROP TABLE basket_items;"
                + create.replace("IF NOT EXISTS ", "")
                + "INSERT INTO basket_items SELECT * FROM old_rows; DROP TABLE old_rows;"
                "CREATE INDEX idx_basket_items_item ON basket_items (item_id);"
                "COMMIT;"
            )
        finally:
            connection.close()
        self.assertEqual(self.services.database.observed_count_limit_state(), SCHEMA_LEGACY)

    def rows(self) -> list[tuple]:
        connection = sqlite3.connect(self.db_path)
        try:
            return connection.execute(
                "SELECT * FROM basket_items ORDER BY transaction_id, item_id"
            ).fetchall()
        finally:
            connection.close()

    def import_count(self) -> int:
        return self.services.database.fetch_all("SELECT COUNT(*) AS n FROM import_history")[0]["n"]

    def write_raw_count(self, value: int) -> None:
        connection = sqlite3.connect(self.db_path)
        try:
            connection.execute("UPDATE basket_items SET observed_count = ? WHERE rowid = 1", (value,))
            connection.commit()
        finally:
            connection.close()

    def test_upgrade_keeps_data_and_enforces_check(self) -> None:
        """MIG-01 Start-up on an old-schema database upgrades the table in place: same rows (user edit kept), no re-import, data_version unchanged, backup written, CHECK now enforced. Expected: state 'existing', schema 'current', rows equal, 1 backup, count 1001 rejected."""
        before_rows = self.rows()
        before_version = self.repo.data_version()
        imports_before = self.import_count()
        message = self.services.initialise(auto_import=True)
        self.assertEqual(self.services.startup_state, STATE_EXISTING)
        self.assertEqual(self.services.schema_status, MIGRATION_DONE)
        self.assertIn("schema upgraded", message)
        self.assertEqual(self.services.database.observed_count_limit_state(), SCHEMA_CURRENT)
        self.assertEqual(self.rows(), before_rows)
        self.assertIn(7, [row[2] for row in self.rows()])
        self.assertEqual(self.repo.data_version(), before_version)
        self.assertEqual(self.import_count(), imports_before)
        backups = list(self.services.config.backups_dir.glob("*before_schema_upgrade*.db"))
        self.assertEqual(len(backups), 1)
        with self.assertRaises(sqlite3.IntegrityError):
            self.write_raw_count(1001)
        report = self.services.database.integrity_report()
        self.assertEqual((report["integrity_check"], report["foreign_key_violations"]), ("ok", 0))

    def test_second_start_is_a_no_op(self) -> None:
        """MIG-02 A second start after the upgrade changes nothing and makes no new backup. Expected: schema_status 'not_needed', still one backup."""
        self.services.initialise()
        self.services.initialise()
        self.assertEqual(self.services.schema_status, MIGRATION_NOT_NEEDED)
        self.assertEqual(len(list(self.services.config.backups_dir.glob("*before_schema_upgrade*.db"))), 1)

    def test_rows_above_limit_are_not_migrated(self) -> None:
        """MIG-03 An old database holding a count above 1000 is NOT changed; a warning explains why. Expected: schema_status 'skipped', still legacy, rows unchanged, no backup, message mentions 'NOT upgraded'."""
        self.write_raw_count(1500)
        before_rows = self.rows()
        message = self.services.initialise()
        self.assertEqual(self.services.schema_status, MIGRATION_SKIPPED)
        self.assertIn("NOT upgraded", message)
        self.assertEqual(self.services.database.observed_count_limit_state(), SCHEMA_LEGACY)
        self.assertEqual(self.rows(), before_rows)
        self.assertEqual(list(self.services.config.backups_dir.glob("*before_schema_upgrade*.db")), [])

    def test_failure_rolls_back(self) -> None:
        """MIG-04 A failing verification inside the upgrade transaction rolls everything back: the old table and rows remain and the app still starts. Expected: DatabaseError from the manager; after initialise schema_status 'failed', still legacy, rows equal, no 'basket_items_upgrade' table."""
        before_rows = self.rows()
        database = self.services.database
        real = database.transaction

        def sabotaged_transaction():
            context = real()
            connection = context.__enter__()
            # Remove one copied row just before the verification step.
            original_execute = connection.execute

            class Wrapper:
                def __getattr__(self, name):
                    return getattr(connection, name)

                def execute(self, sql, *args):
                    if sql.startswith("ALTER TABLE basket_items_upgrade"):
                        original_execute("DELETE FROM basket_items_upgrade WHERE rowid = 1;")
                    return original_execute(sql, *args)

            class Context:
                def __enter__(self):
                    return Wrapper()

                def __exit__(self, *exc):
                    return context.__exit__(*exc)

            return Context()

        with mock.patch.object(database, "transaction", side_effect=sabotaged_transaction):
            with self.assertRaises(DatabaseError):
                database.migrate_observed_count_limit(self.services.config.backups_dir)
            self.services.initialise()
        self.assertEqual(self.services.schema_status, "failed")
        self.assertEqual(database.observed_count_limit_state(), SCHEMA_LEGACY)
        self.assertEqual(self.rows(), before_rows)
        tables = [
            row["name"] for row in database.fetch_all("SELECT name FROM sqlite_master WHERE type='table'")
        ]
        self.assertNotIn("basket_items_upgrade", tables)

    def test_new_database_needs_no_upgrade(self) -> None:
        """MIG-05 A database created from the current schema is reported as current and left alone. Expected: 'current' after rebuilding with the current schema; migrate returns 'not_needed'."""
        self.db_path.unlink()
        self.services.database.initialise_schema()
        self.assertEqual(self.services.database.observed_count_limit_state(), SCHEMA_CURRENT)
        status, _ = self.services.database.migrate_observed_count_limit(self.services.config.backups_dir)
        self.assertEqual(status, MIGRATION_NOT_NEEDED)
