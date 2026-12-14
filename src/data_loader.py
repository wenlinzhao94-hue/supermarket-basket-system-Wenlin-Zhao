"""Reading and checking the raw supermarket CSV file."""

from __future__ import annotations

import io
import shutil
from datetime import datetime
from pathlib import Path

import pandas as pd

from src.activity_logger import ActivityLogger

REQUIRED_COLUMNS = ("Member_number", "Date", "itemDescription")
SUPPORTED_ENCODINGS = ("utf-8-sig", "cp1252")
MAX_UPLOAD_BYTES = 50 * 1024 * 1024


class DataLoadError(Exception):
    """Raised when a CSV file cannot be used as a basket dataset."""


class DataLoader:
    """Load the basket CSV file, validate its structure and keep it unchanged.

    Every column is read as text (``dtype=str``) so that the cleaner, not
    pandas, decides how member numbers and dates are interpreted. The original
    file is only ever read, never written.
    """

    def __init__(self, logger: ActivityLogger | None = None) -> None:
        self.logger = logger
        self.last_encoding: str | None = None
        self.last_source: str | None = None

    # ------------------------------------------------------------------ public
    def load_csv(self, csv_path: Path | str) -> pd.DataFrame:
        """Read a CSV file from disk and return the three required columns."""
        path = Path(csv_path)
        try:
            if not path.exists():
                raise DataLoadError(f"File not found: {path.name}")
            if not path.is_file():
                raise DataLoadError(f"'{path.name}' is not a file.")
            if path.suffix.lower() != ".csv":
                raise DataLoadError(f"'{path.name}' is not a CSV file. Please choose a .csv file.")
            if path.stat().st_size == 0:
                raise DataLoadError(f"'{path.name}' is empty.")
            frame = self._read_bytes(path.read_bytes(), path.name)
        except DataLoadError as error:
            self._log_failure(error)
            raise
        except OSError as error:
            wrapped = DataLoadError(f"Could not read '{path.name}': {error.strerror}")
            self._log_failure(wrapped)
            raise wrapped from error
        self.last_source = path.name
        self._log_success(path.name, frame)
        return frame

    def load_uploaded_file(self, content: bytes, file_name: str) -> pd.DataFrame:
        """Validate the bytes of a file uploaded through the user interface."""
        try:
            if not file_name.lower().endswith(".csv"):
                raise DataLoadError(f"'{file_name}' is not a CSV file. Please upload a .csv file.")
            if not content:
                raise DataLoadError(f"'{file_name}' is empty.")
            if len(content) > MAX_UPLOAD_BYTES:
                raise DataLoadError("The uploaded file is larger than 50 MB.")
            frame = self._read_bytes(content, file_name)
        except DataLoadError as error:
            self._log_failure(error)
            raise
        self.last_source = file_name
        self._log_success(file_name, frame)
        return frame

    @staticmethod
    def save_upload_copy(content: bytes, file_name: str, uploads_dir: Path) -> Path:
        """Store a timestamped copy of an uploaded file without touching other files."""
        uploads_dir.mkdir(parents=True, exist_ok=True)
        safe_name = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in file_name)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        target = uploads_dir / f"{stamp}_{safe_name}"
        target.write_bytes(content)
        return target

    @staticmethod
    def copy_dataset(source: Path, target: Path) -> Path:
        """Copy a dataset file (the source file is left untouched)."""
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        return target

    @staticmethod
    def validate_columns(frame: pd.DataFrame) -> pd.DataFrame:
        """Check the required columns exist and return only those columns."""
        frame = frame.rename(columns=lambda column: str(column).strip())
        missing = [column for column in REQUIRED_COLUMNS if column not in frame.columns]
        if missing:
            raise DataLoadError(
                "The file is missing required column(s): "
                + ", ".join(missing)
                + ". Expected columns: "
                + ", ".join(REQUIRED_COLUMNS)
                + "."
            )
        return frame.loc[:, list(REQUIRED_COLUMNS)].copy()

    # ----------------------------------------------------------------- helpers
    def _read_bytes(self, content: bytes, name: str) -> pd.DataFrame:
        """Decode the bytes with a supported encoding and parse them as CSV."""
        text = None
        for encoding in SUPPORTED_ENCODINGS:
            try:
                text = content.decode(encoding)
                self.last_encoding = encoding
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            raise DataLoadError(
                f"'{name}' uses an unsupported text encoding. Save it as UTF-8 and try again."
            )
        if "\x00" in text:
            raise DataLoadError(f"'{name}' looks like a binary file, not a CSV text file.")
        if not text.strip():
            raise DataLoadError(f"'{name}' is empty.")
        try:
            frame = pd.read_csv(io.StringIO(text), dtype=str, skipinitialspace=False)
        except pd.errors.EmptyDataError as error:
            raise DataLoadError(f"'{name}' has no columns or rows.") from error
        except pd.errors.ParserError as error:
            raise DataLoadError(f"'{name}' is not a valid CSV file: {error}") from error
        frame = self.validate_columns(frame)
        if frame.empty:
            raise DataLoadError(f"'{name}' contains column headers but no data rows.")
        return frame.reset_index(drop=True)

    def _log_success(self, name: str, frame: pd.DataFrame) -> None:
        if self.logger:
            self.logger.log_action(
                "DATA_LOAD",
                f"Loaded '{name}' ({len(frame)} rows, encoding={self.last_encoding}).",
            )

    def _log_failure(self, error: Exception) -> None:
        if self.logger:
            self.logger.log_error("DATA_LOAD", error)
