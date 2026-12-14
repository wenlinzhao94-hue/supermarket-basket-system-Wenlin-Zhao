"""Shared helpers: temporary configuration, databases and small test datasets.

Every test builds its own temporary folder, so the real database, logs,
exports and the original CSV are never touched.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from src.app_config import AppConfig
from src.data_cleaner import DataCleaner
from src.system_services import SystemServices

PROJECT_ROOT = Path(__file__).resolve().parent.parent
REAL_CSV = PROJECT_ROOT / "data" / "Supermarket_dataset_PAI.csv"

# Small dataset with hand-calculated results (see test_analytics.py).
SMALL_CSV = """Member_number,Date,itemDescription
1,05-01-2015,milk
1,05-01-2015,bread
1,05-01-2015,bread
1,10-02-2015,milk
1,10-02-2015,eggs
2,05-01-2015,milk
2,05-01-2015,Bread
2,31-12-2014,eggs
3,10-02-2015,butter
3,10-02-2015,milk
3,10-02-2015,  EGGS
"""


def raw_frame(rows: list[tuple[object, object, object]]) -> pd.DataFrame:
    """Build a raw DataFrame with the three CSV columns as text."""
    return pd.DataFrame(rows, columns=["Member_number", "Date", "itemDescription"], dtype=object)


class TempSystemTestCase(unittest.TestCase):
    """Creates a full system (config, DB, folders) inside a temporary folder."""

    csv_text: str = SMALL_CSV
    duplicate_mode: str = "preserve"
    import_data: bool = True

    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="sbs_test_"))
        self.csv_path = self.temp_dir / "data" / "test_basket.csv"
        self.csv_path.parent.mkdir(parents=True, exist_ok=True)
        self.csv_path.write_text(self.csv_text, encoding="utf-8")
        self.config_path = write_temp_config(self.temp_dir, self.csv_path, self.duplicate_mode)
        self.services = SystemServices.build(AppConfig.load(self.config_path))
        self.services.database.initialise_schema()
        if self.import_data:
            prepared = self.services.prepare_from_path(self.csv_path, self.duplicate_mode)
            self.services.import_prepared(prepared, make_backup=False)
        self.repo = self.services.repository
        self.db = self.services.database
        self.analytics = self.services.analytics
        self.algorithms = self.services.algorithms

    def tearDown(self) -> None:
        self.services.logger.close()
        shutil.rmtree(self.temp_dir, ignore_errors=True)


def write_temp_config(temp_dir: Path, csv_path: Path, duplicate_mode: str = "preserve") -> Path:
    """Copy config.json, pointing every writable path into ``temp_dir``."""
    config = json.loads((PROJECT_ROOT / "config.json").read_text(encoding="utf-8"))
    paths = config["paths"]
    paths["default_csv"] = str(csv_path)
    paths["schema"] = str(PROJECT_ROOT / "database" / "schema.sql")
    paths["example_queries"] = str(PROJECT_ROOT / "database" / "example_queries.sql")
    for key in (
        "uploads_dir",
        "database",
        "backups_dir",
        "exports_dir",
        "charts_dir",
        "logs_dir",
        "evidence_dir",
    ):
        paths[key] = str(temp_dir / paths[key])
    config["cleaning"]["duplicate_mode"] = duplicate_mode
    config["charts"]["dpi"] = 60  # keeps chart tests fast; 300 DPI is tested separately
    config_path = temp_dir / "config.json"
    config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    return config_path


def clean(rows: list[tuple[object, object, object]], mode: str = "preserve"):
    """Clean raw rows with a given duplicate mode."""
    return DataCleaner(mode).clean(raw_frame(rows))
