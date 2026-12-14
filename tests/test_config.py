"""Tests for AppConfig (config.json loading and validation)."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from src.app_config import AppConfig, ConfigError
from tests.helpers import PROJECT_ROOT, write_temp_config


class ConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp(prefix="sbs_cfg_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)

    def test_project_config_loads(self) -> None:
        """CFG-01 The shipped config.json is valid and uses relative paths. Expected: preserve mode, Top-K 10, 300 DPI, paths inside the project."""
        config = AppConfig.load(PROJECT_ROOT / "config.json")
        self.assertEqual(
            (config.duplicate_mode, config.default_top_k, config.chart_dpi), ("preserve", 10, 300)
        )
        self.assertEqual(config.database_path, PROJECT_ROOT / "database" / "supermarket.db")
        self.assertEqual(config.default_csv.name, "Supermarket_dataset_PAI.csv")

    def test_directories_created(self) -> None:
        """CFG-02 ensure_directories creates every output folder. Expected: exports, charts, logs, backups and uploads exist."""
        config = AppConfig.load(write_temp_config(self.folder, self.folder / "x.csv"))
        config.ensure_directories()
        for folder in (
            config.exports_dir,
            config.charts_dir,
            config.logs_dir,
            config.backups_dir,
            config.uploads_dir,
        ):
            self.assertTrue(folder.is_dir(), folder)

    def test_invalid_values(self) -> None:
        """CFG-03 Invalid settings are refused with ConfigError. Expected: unknown mode, negative Top-K, bad JSON, missing key and missing file all fail."""
        base = json.loads((PROJECT_ROOT / "config.json").read_text(encoding="utf-8"))
        bad_mode = json.loads(json.dumps(base))
        bad_mode["cleaning"]["duplicate_mode"] = "merge"
        bad_k = json.loads(json.dumps(base))
        bad_k["analysis"]["default_top_k"] = -1
        missing = json.loads(json.dumps(base))
        del missing["charts"]
        cases = [json.dumps(bad_mode), json.dumps(bad_k), json.dumps(missing)]
        cases.append("{not json")
        for index, text in enumerate(cases):
            path = self.folder / f"bad_{index}.json"
            path.write_text(text, encoding="utf-8")
            with self.subTest(case=index):
                with self.assertRaises(ConfigError):
                    AppConfig.load(path)
        with self.assertRaises(ConfigError):
            AppConfig.load(self.folder / "does_not_exist.json")


if __name__ == "__main__":
    unittest.main()
