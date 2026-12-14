"""CSV exports of cleaned data, filtered results, analytics and algorithm output."""

from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

import pandas as pd

from src.activity_logger import ActivityLogger


class ExportError(Exception):
    """Raised when an export file cannot be written."""


class ReportExporter:
    """Write DataFrames and reports to the ``exports`` folder as CSV files.

    File names get a timestamp by default so earlier exports are never
    overwritten. ``to_csv_bytes`` gives the same CSV text for browser
    downloads without creating a file.
    """

    def __init__(self, exports_dir: Path, logger: ActivityLogger | None = None) -> None:
        self.exports_dir = Path(exports_dir)
        self.exports_dir.mkdir(parents=True, exist_ok=True)
        self.logger = logger

    @staticmethod
    def safe_name(name: str) -> str:
        """Turn any label into a safe file name (letters, digits, _ - .)."""
        cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._")
        return cleaned or "export"

    def _target(self, name: str, suffix: str, timestamp: bool, folder: Path | None = None) -> Path:
        base = self.safe_name(name)
        if base.lower().endswith(suffix):
            base = base[: -len(suffix)]
        if timestamp:
            base = f"{base}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        return (folder or self.exports_dir) / f"{base}{suffix}"

    @staticmethod
    def to_csv_bytes(frame: pd.DataFrame, index: bool = False) -> bytes:
        """CSV text (UTF-8) for a Streamlit download button."""
        return frame.to_csv(index=index).encode("utf-8")

    def export_dataframe(
        self,
        frame: pd.DataFrame,
        name: str,
        index: bool = False,
        timestamp: bool = True,
        folder: Path | None = None,
    ) -> Path:
        """Write one DataFrame to ``exports/<name>[_timestamp].csv``."""
        if frame is None:
            raise ExportError("There is no data to export.")
        path = self._target(name, ".csv", timestamp, folder)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            frame.to_csv(path, index=index, encoding="utf-8")
        except OSError as error:
            if self.logger:
                self.logger.log_error("EXPORT", error)
            raise ExportError(f"Could not write {path.name}: {error.strerror}") from error
        if self.logger:
            self.logger.log_action("EXPORT", f"Exported {len(frame)} rows to {path.name}.")
        return path

    def export_cleaned_data(self, valid_records: pd.DataFrame, timestamp: bool = True) -> Path:
        """Row-level cleaned records (ISO dates, standard item names, basket IDs)."""
        return self.export_dataframe(valid_records, "cleaned_supermarket_data", timestamp=timestamp)

    def export_rejected_records(self, rejected: pd.DataFrame, timestamp: bool = True) -> Path:
        """Rows that failed validation, with the reason for each."""
        return self.export_dataframe(rejected, "rejected_records", timestamp=timestamp)

    def export_cleaning_report(self, report: Mapping[str, Any], timestamp: bool = True) -> tuple[Path, Path]:
        """Cleaning report as CSV (metric, value) and as JSON."""
        rows = []
        for key, value in report.items():
            if isinstance(value, dict):
                for sub_key, sub_value in value.items():
                    rows.append({"metric": f"{key}.{sub_key}", "value": sub_value})
            else:
                rows.append({"metric": key, "value": value})
        csv_path = self.export_dataframe(pd.DataFrame(rows), "cleaning_report", timestamp=timestamp)
        json_path = csv_path.with_suffix(".json")
        json_path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        return csv_path, json_path

    def export_report_bundle(
        self,
        tables: Mapping[str, pd.DataFrame],
        bundle_name: str = "analytics_report",
        timestamp: bool = True,
    ) -> Path:
        """Write several tables into one timestamped folder (one CSV each)."""
        folder = self._target(bundle_name, "", timestamp)
        folder.mkdir(parents=True, exist_ok=True)
        for name, frame in tables.items():
            self.export_dataframe(frame, name, timestamp=False, folder=folder)
        if self.logger:
            self.logger.log_action(
                "EXPORT", f"Exported report bundle {folder.name} with {len(tables)} tables."
            )
        return folder

    @staticmethod
    def zip_bytes(tables: Mapping[str, pd.DataFrame]) -> bytes:
        """All tables as CSV files inside one ZIP archive (for a single download)."""
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, frame in tables.items():
                archive.writestr(f"{ReportExporter.safe_name(name)}.csv", frame.to_csv(index=False))
        return buffer.getvalue()

    @staticmethod
    def overview_frame(overview: Mapping[str, Any]) -> pd.DataFrame:
        """Turn the overview dictionary into a two-column table."""
        # dtype=object keeps whole numbers as integers (e.g. 3898, not 3898.0).
        return pd.DataFrame(
            {"metric": list(overview.keys()), "value": pd.Series(list(overview.values()), dtype=object)}
        )
