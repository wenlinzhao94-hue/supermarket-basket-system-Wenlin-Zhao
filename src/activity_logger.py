"""User activity and error logging built on Python's ``logging`` module.

Log lines record *what* happened (action type, counts, identifiers such as a
basket ID) but never dump full member histories or whole transaction tables.
"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(action)-16s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


class ActivityLogger:
    """Write timestamped activity records to ``logs/activity.log``.

    Action categories used across the system: STARTUP, DATA_LOAD, DATA_CLEAN,
    DATA_IMPORT, DB_QUERY, CRUD_CREATE, CRUD_READ, CRUD_UPDATE, CRUD_DELETE,
    FILTER, EXPORT, ALGORITHM, CHART and ERROR.
    """

    def __init__(
        self,
        log_dir: Path,
        file_name: str = "activity.log",
        level: str = "INFO",
        max_bytes: int = 1_000_000,
        backup_count: int = 3,
        logger_name: str = "supermarket_basket_system",
    ) -> None:
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = self.log_dir / file_name
        # A distinct logger per log file keeps test logs away from the real log.
        self._logger = logging.getLogger(f"{logger_name}.{self.log_path.resolve()}")
        self._logger.setLevel(getattr(logging, level.upper(), logging.INFO))
        self._logger.propagate = False

        # Streamlit re-runs the script on every interaction; only attach the
        # file handler once so lines are not written several times.
        if not self._logger.handlers:
            handler = RotatingFileHandler(
                self.log_path,
                maxBytes=max_bytes,
                backupCount=backup_count,
                encoding="utf-8",
            )
            handler.setFormatter(logging.Formatter(LOG_FORMAT, DATE_FORMAT))
            self._logger.addHandler(handler)

    def log_action(self, action: str, message: str, level: int = logging.INFO) -> None:
        """Record a user or system action under an action category."""
        self._logger.log(level, message, extra={"action": action.upper()})

    def log_warning(self, action: str, message: str) -> None:
        """Record a rejected input or other non-fatal problem."""
        self.log_action(action, message, logging.WARNING)

    def log_error(self, action: str, error: BaseException | str) -> None:
        """Record an error together with its exception type."""
        if isinstance(error, BaseException):
            text = f"{type(error).__name__}: {error}"
        else:
            text = str(error)
        self.log_action("ERROR", f"[{action.upper()}] {text}", logging.ERROR)

    def read_recent(self, max_lines: int = 200) -> list[str]:
        """Return the most recent log lines (newest last) for display."""
        if not self.log_path.exists():
            return []
        for handler in self._logger.handlers:
            handler.flush()
        with self.log_path.open("r", encoding="utf-8", errors="replace") as file:
            lines = file.readlines()
        return [line.rstrip("\n") for line in lines[-max_lines:]]

    def close(self) -> None:
        """Release the log file handles (used by tests before deleting temporary folders)."""
        for handler in list(self._logger.handlers):
            handler.close()
            self._logger.removeHandler(handler)
