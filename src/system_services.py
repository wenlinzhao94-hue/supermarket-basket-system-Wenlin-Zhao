"""Composition root: creates every service once and runs the import workflow.

Keeping object creation here means the Streamlit interface, the evidence
script and the tests all build the system in exactly the same way.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from src.activity_logger import ActivityLogger
from src.algorithm_service import AlgorithmService
from src.app_config import AppConfig
from src.basket_analytics import BasketAnalytics
from src.basket_repository import BasketRepository
from src.data_cleaner import CleaningResult, DataCleaner
from src.data_loader import DataLoader, DataLoadError
from src.database_manager import MIGRATION_NOT_NEEDED, DatabaseError, DatabaseManager
from src.report_exporter import ReportExporter
from src.validators import ValidationError
from src.visualisation_service import VisualisationService

# Possible results of SystemServices.initialise (stored in ``startup_state``).
STATE_EXISTING = "existing_data"
STATE_EMPTY_BY_USER = "empty_after_user_deletion"
STATE_FIRST_IMPORT = "first_run_import"
STATE_IMPORT_FAILED = "first_run_import_failed"
STATE_NO_SOURCE = "default_csv_missing"
STATE_EMPTY = "empty_no_auto_import"


@dataclass
class PreparedDataset:
    """A loaded and cleaned dataset that is ready to import."""

    raw: pd.DataFrame
    result: CleaningResult
    source_name: str
    source_sha256: str


@dataclass
class SystemServices:
    """All services of the application, wired together."""

    config: AppConfig
    logger: ActivityLogger
    loader: DataLoader
    database: DatabaseManager
    repository: BasketRepository
    analytics: BasketAnalytics
    algorithms: AlgorithmService
    charts: VisualisationService
    exporter: ReportExporter
    startup_state: str = ""
    schema_status: str = ""

    @classmethod
    def build(cls, config: AppConfig) -> "SystemServices":
        """Create directories, the logger and every service object."""
        config.ensure_directories()
        logger = ActivityLogger(
            config.logs_dir,
            config.log_file_name,
            config.log_level,
            config.log_max_bytes,
            config.log_backup_count,
        )
        database = DatabaseManager(config.database_path, config.schema_path, logger)
        return cls(
            config=config,
            logger=logger,
            loader=DataLoader(logger),
            database=database,
            repository=BasketRepository(database, logger),
            analytics=BasketAnalytics(database, logger),
            algorithms=AlgorithmService(database, logger),
            charts=VisualisationService(
                config.charts_dir,
                config.chart_dpi,
                (config.figure_width, config.figure_height),
                config.primary_colour,
                config.secondary_colour,
                config.text_colour,
                config.muted_colour,
                logger,
            ),
            exporter=ReportExporter(config.exports_dir, logger),
        )

    # ------------------------------------------------------------ startup
    def initialise(self, auto_import: bool = True) -> str:
        """Create the schema if needed and decide whether a first import is due.

        The decision uses the persistent initialisation state, not just whether
        the tables are empty:

        * ``STATE_EXISTING`` - data is stored; nothing is changed.
        * ``STATE_EMPTY_BY_USER`` - the database was initialised before but the
          user has deleted every basket; it stays empty (no automatic re-import).
        * ``STATE_FIRST_IMPORT`` - a brand-new database; the default CSV is
          imported once, inside one transaction.
        * ``STATE_IMPORT_FAILED`` / ``STATE_NO_SOURCE`` - the first import could
          not run; the database is left uninitialised so a later start (or a
          manual import on the Data Management page) can try again.
        * ``STATE_EMPTY`` - empty and ``auto_import`` is False.

        The chosen state is stored in ``startup_state`` for the interface.

        A database created by an earlier version of schema.sql (basket_items
        without the ``observed_count <= 1000`` CHECK) is upgraded in place by
        ``DatabaseManager.migrate_observed_count_limit`` - backup first, one
        transaction, no re-import, no data changed. The result is stored in
        ``schema_status`` and put in front of the returned message.
        """
        self.database.initialise_schema()
        schema_note = self._upgrade_schema()
        message = self._open_data(auto_import)
        return f"{schema_note} {message}" if schema_note else message

    def _upgrade_schema(self) -> str:
        """Apply the observed_count limit to a legacy database; '' when nothing was needed."""
        try:
            self.schema_status, note = self.database.migrate_observed_count_limit(self.config.backups_dir)
        except DatabaseError as error:  # rolled back: the old table and its data are unchanged
            self.schema_status = "failed"
            self.logger.log_error("SCHEMA", f"Schema upgrade failed and was rolled back: {error}")
            return f"Schema upgrade failed and was rolled back; the data is unchanged ({error})."
        return "" if self.schema_status == MIGRATION_NOT_NEEDED else note

    def _open_data(self, auto_import: bool) -> str:
        """Decide what to do with the stored data (see ``initialise``)."""
        if self.repository.is_populated():
            self.startup_state = STATE_EXISTING
            self.logger.log_action("STARTUP", "Existing database opened; data kept unchanged.")
            return "Existing database loaded."
        if self.repository.is_initialised():
            self.startup_state = STATE_EMPTY_BY_USER
            self.logger.log_action(
                "STARTUP", "Database is initialised but empty (data deleted by the user); not re-imported."
            )
            return (
                "The database contains no baskets because all data was deleted. "
                "It was not re-imported automatically. Use the Data Management page to import a CSV."
            )
        if not auto_import:
            self.startup_state = STATE_EMPTY
            return "Database is empty."
        if not self.config.default_csv.exists():
            self.startup_state = STATE_NO_SOURCE
            self.logger.log_warning("STARTUP", "Database is empty and the default CSV was not found.")
            return "Database is empty and the default CSV file was not found. Upload a CSV on the Data Management page."
        try:
            prepared = self.prepare_from_path(self.config.default_csv, self.config.duplicate_mode)
            self.import_prepared(prepared, make_backup=False)
        except (DataLoadError, ValidationError, DatabaseError) as error:
            # import_cleaned_data runs in one transaction, so nothing was stored
            # and the database is still uninitialised.
            self.startup_state = STATE_IMPORT_FAILED
            self.logger.log_error("STARTUP", f"First-run import failed: {error}")
            return (
                f"First-run import of the default CSV failed: {error} "
                "The database was left empty. Fix the file or upload a CSV on the Data Management page."
            )
        self.startup_state = STATE_FIRST_IMPORT
        return f"First run: imported {prepared.source_name} ({prepared.result.report['retained_records']} records)."

    # ------------------------------------------------------------- import
    def prepare_from_path(self, path: Path, duplicate_mode: str) -> PreparedDataset:
        """Load and clean a CSV file from disk (the file itself is not modified)."""
        raw = self.loader.load_csv(path)
        cleaner = DataCleaner(duplicate_mode, self.config.source_date_format, self.logger)
        return PreparedDataset(
            raw, cleaner.clean(raw), Path(path).name, self.file_sha256(Path(path).read_bytes())
        )

    def prepare_from_upload(self, content: bytes, file_name: str, duplicate_mode: str) -> PreparedDataset:
        """Load and clean uploaded bytes and keep a timestamped copy in data/uploads."""
        raw = self.loader.load_uploaded_file(content, file_name)
        self.loader.save_upload_copy(content, file_name, self.config.uploads_dir)
        cleaner = DataCleaner(duplicate_mode, self.config.source_date_format, self.logger)
        return PreparedDataset(raw, cleaner.clean(raw), file_name, self.file_sha256(content))

    def import_prepared(
        self, prepared: PreparedDataset, make_backup: bool = True
    ) -> tuple[dict[str, int], Path | None]:
        """Back up the current database (optional) and replace its data."""
        backup_path = None
        if make_backup and self.repository.is_populated():
            backup_path = self.database.backup(self.config.backups_dir, "before_import")
        summary = self.repository.import_cleaned_data(
            prepared.result, prepared.source_name, prepared.source_sha256
        )
        return summary, backup_path

    def is_same_as_last_import(self, prepared: PreparedDataset) -> bool:
        """True when this exact file was last imported with the same duplicate mode."""
        last = self.repository.last_import()
        return bool(
            last
            and last["source_sha256"] == prepared.source_sha256
            and last["duplicate_mode"] == prepared.result.report["duplicate_mode"]
        )

    @staticmethod
    def file_sha256(content: bytes) -> str:
        return hashlib.sha256(content).hexdigest()
