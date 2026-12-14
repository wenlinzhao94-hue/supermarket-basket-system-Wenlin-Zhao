"""Application configuration loaded from ``config.json``.

All paths in the configuration file are relative to the project root, so the
project can be started from any folder without editing paths (verified on Linux only).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.json"

VALID_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
VALID_DUPLICATE_MODES = {"preserve", "remove"}


class ConfigError(Exception):
    """Raised when the configuration file is missing or invalid."""


@dataclass(frozen=True)
class AppConfig:
    """Validated, read-only application settings with absolute paths."""

    project_root: Path
    default_csv: Path
    uploads_dir: Path
    database_path: Path
    schema_path: Path
    example_queries_path: Path
    backups_dir: Path
    exports_dir: Path
    charts_dir: Path
    logs_dir: Path
    evidence_dir: Path
    log_level: str
    log_file_name: str
    log_max_bytes: int
    log_backup_count: int
    duplicate_mode: str
    source_date_format: str
    default_top_k: int
    min_cooccurrence: int
    network_top_k: int
    sql_result_row_limit: int
    chart_dpi: int
    figure_width: float
    figure_height: float
    primary_colour: str
    secondary_colour: str
    text_colour: str
    muted_colour: str

    @classmethod
    def load(cls, config_path: Path | str | None = None) -> "AppConfig":
        """Read and validate a JSON configuration file.

        Relative paths inside the file are resolved against the folder that
        contains the configuration file (normally the project root).
        """
        path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
        if not path.is_file():
            raise ConfigError(f"Configuration file not found: {path}")
        try:
            raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            raise ConfigError(f"Configuration file is not valid JSON: {error}") from error

        root = path.resolve().parent
        try:
            paths = raw["paths"]
            logging_cfg = raw["logging"]
            cleaning = raw["cleaning"]
            analysis = raw["analysis"]
            charts = raw["charts"]

            def resolve(key: str) -> Path:
                return (root / paths[key]).resolve()

            config = cls(
                project_root=root,
                default_csv=resolve("default_csv"),
                uploads_dir=resolve("uploads_dir"),
                database_path=resolve("database"),
                schema_path=resolve("schema"),
                example_queries_path=resolve("example_queries"),
                backups_dir=resolve("backups_dir"),
                exports_dir=resolve("exports_dir"),
                charts_dir=resolve("charts_dir"),
                logs_dir=resolve("logs_dir"),
                evidence_dir=resolve("evidence_dir"),
                log_level=str(logging_cfg["level"]).upper(),
                log_file_name=str(logging_cfg["file_name"]),
                log_max_bytes=int(logging_cfg["max_bytes"]),
                log_backup_count=int(logging_cfg["backup_count"]),
                duplicate_mode=str(cleaning["duplicate_mode"]).lower(),
                source_date_format=str(cleaning["source_date_format"]),
                default_top_k=int(analysis["default_top_k"]),
                min_cooccurrence=int(analysis["min_cooccurrence"]),
                network_top_k=int(analysis["network_top_k"]),
                sql_result_row_limit=int(analysis["sql_result_row_limit"]),
                chart_dpi=int(charts["dpi"]),
                figure_width=float(charts["figure_width"]),
                figure_height=float(charts["figure_height"]),
                primary_colour=str(charts["primary_colour"]),
                secondary_colour=str(charts["secondary_colour"]),
                text_colour=str(charts["text_colour"]),
                muted_colour=str(charts["muted_colour"]),
            )
        except KeyError as error:
            raise ConfigError(f"Configuration setting is missing: {error}") from error
        except (TypeError, ValueError) as error:
            raise ConfigError(f"Configuration value has the wrong type: {error}") from error

        config.validate()
        return config

    def validate(self) -> None:
        """Check that the settings have sensible values."""
        if self.log_level not in VALID_LOG_LEVELS:
            raise ConfigError(f"Unknown log level '{self.log_level}'.")
        if self.duplicate_mode not in VALID_DUPLICATE_MODES:
            raise ConfigError(f"duplicate_mode must be one of {sorted(VALID_DUPLICATE_MODES)}.")
        positive = {
            "default_top_k": self.default_top_k,
            "min_cooccurrence": self.min_cooccurrence,
            "network_top_k": self.network_top_k,
            "sql_result_row_limit": self.sql_result_row_limit,
            "dpi": self.chart_dpi,
            "max_bytes": self.log_max_bytes,
        }
        for name, value in positive.items():
            if value <= 0:
                raise ConfigError(f"Configuration value '{name}' must be positive.")
        if self.figure_width <= 0 or self.figure_height <= 0:
            raise ConfigError("Figure width and height must be positive.")

    def display_path(self, path: Path) -> str:
        """Path relative to the project root when possible (for on-screen messages)."""
        try:
            return path.relative_to(self.project_root).as_posix()
        except ValueError:
            return str(path)

    def ensure_directories(self) -> None:
        """Create every output directory the program writes to."""
        folders = [
            self.uploads_dir,
            self.database_path.parent,
            self.backups_dir,
            self.exports_dir,
            self.charts_dir,
            self.logs_dir,
            self.evidence_dir,
        ]
        for folder in folders:
            folder.mkdir(parents=True, exist_ok=True)
