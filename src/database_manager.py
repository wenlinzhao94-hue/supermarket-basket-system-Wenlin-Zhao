"""SQLite connection, schema and transaction management."""

from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator, Sequence

import pandas as pd

from src.activity_logger import ActivityLogger
from src.validators import MAX_OBSERVED_COUNT

MAX_COUNT = MAX_OBSERVED_COUNT  # the same limit as the CHECK in schema.sql
_LIMIT_CHECK = f"observed_count <= {MAX_COUNT}"
SCHEMA_CURRENT = "current"
SCHEMA_LEGACY = "legacy"
SCHEMA_MISSING = "missing"
MIGRATION_NOT_NEEDED = "not_needed"
MIGRATION_DONE = "migrated"
MIGRATION_SKIPPED = "skipped"

EXPECTED_TABLES = (
    "members",
    "items",
    "transactions",
    "basket_items",
    "import_history",
    "app_metadata",
)

# Keywords that may not appear in a user-written read-only query. They are
# looked for only in SQL code, never inside string literals, quoted
# identifiers or comments (see ``_sql_code_only``). ``REPLACE`` is checked
# only as ``REPLACE INTO`` because replace() is a normal string function.
_FORBIDDEN_SQL_WORDS = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|ATTACH|DETACH|PRAGMA|"
    r"VACUUM|REINDEX|ANALYZE|BEGIN|COMMIT|ROLLBACK|SAVEPOINT|RELEASE|TRIGGER)\b"
    r"|\bREPLACE\s+INTO\b",
    re.IGNORECASE,
)

# sqlite3 authorizer action codes that a read-only query needs. Every other
# action (writes, PRAGMA, ATTACH, ...) is denied by ``_read_only_authorizer``.
_READ_ACTIONS = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
    getattr(sqlite3, "SQLITE_RECURSIVE", 33),
}


def _read_only_authorizer(action: int, *_: object) -> int:
    """SQLite authorizer: allow reading only."""
    return sqlite3.SQLITE_OK if action in _READ_ACTIONS else sqlite3.SQLITE_DENY


def _sql_code_only(sql: str) -> str:
    """Return ``sql`` with literals, quoted identifiers and comments blanked out.

    The result has the same length as the input. Characters inside
    '...' strings (with '' escapes), "..." / `...` / [...] identifiers,
    -- line comments and /* */ block comments become spaces, so keyword and
    semicolon checks only see real SQL code. ``DatabaseError`` is raised for
    an unterminated string, identifier or block comment.
    """
    out: list[str] = []
    i, length = 0, len(sql)
    while i < length:
        char = sql[i]
        if char in "'\"`[":
            closing = "]" if char == "[" else char
            j = i + 1
            while True:
                if j >= length:
                    kind = "string" if char == "'" else "quoted identifier"
                    raise DatabaseError(f"The query has an unterminated {kind}.")
                if sql[j] == closing:
                    # A doubled quote ('' or "") is an escaped quote, not the end.
                    if closing != "]" and j + 1 < length and sql[j + 1] == closing:
                        j += 2
                        continue
                    break
                j += 1
            out.append(char + " " * (j - i - 1) + closing)
            i = j + 1
        elif sql.startswith("--", i):
            end = sql.find("\n", i)
            end = length if end == -1 else end
            out.append(" " * (end - i))
            i = end
        elif sql.startswith("/*", i):
            end = sql.find("*/", i + 2)
            if end == -1:
                raise DatabaseError("The query has an unterminated /* comment.")
            out.append(" " * (end + 2 - i))
            i = end + 2
        else:
            out.append(char)
            i += 1
    return "".join(out)


class DatabaseError(Exception):
    """Raised when a database operation fails; wraps ``sqlite3.Error``."""


class DatabaseManager:
    """Own the SQLite database file, its schema and every connection to it.

    A new short-lived connection is opened for each operation and always
    closed afterwards. This is safe for Streamlit, which may serve requests
    from different threads, and it guarantees that ``PRAGMA foreign_keys = ON``
    is set on every connection.
    """

    def __init__(
        self,
        database_path: Path | str,
        schema_path: Path | str,
        logger: ActivityLogger | None = None,
    ) -> None:
        self.database_path = Path(database_path)
        self.schema_path = Path(schema_path)
        self.logger = logger

    # ------------------------------------------------------------ connections
    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """Open a read/write connection with foreign keys enforced."""
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.database_path, timeout=10)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON;")
            yield connection
        finally:
            connection.close()

    @contextmanager
    def connect_read_only(self) -> Iterator[sqlite3.Connection]:
        """Open a connection that SQLite itself refuses to write through."""
        if not self.database_path.exists():
            raise DatabaseError("The database has not been created yet.")
        uri = f"{self.database_path.resolve().as_uri()}?mode=ro"
        connection = sqlite3.connect(uri, uri=True, timeout=10)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only = ON;")
            # Last line of defence: SQLite itself refuses any non-read action.
            connection.set_authorizer(_read_only_authorizer)
            yield connection
        finally:
            connection.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Run several statements as one unit: commit on success, roll back on error.

        Any ``sqlite3.Error`` is rolled back and re-raised as ``DatabaseError``
        with a readable message; other exceptions are rolled back and re-raised
        unchanged so callers can still see validation errors.
        """
        with self.connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE;")
                yield connection
                connection.commit()
            except sqlite3.IntegrityError as error:
                connection.rollback()
                self._log_db_error(error)
                raise DatabaseError(f"The change breaks a database rule: {error}") from error
            except sqlite3.Error as error:
                connection.rollback()
                self._log_db_error(error)
                raise DatabaseError(f"Database operation failed: {error}") from error
            except BaseException:
                connection.rollback()
                raise

    # ----------------------------------------------------------------- schema
    def initialise_schema(self) -> None:
        """Create the database file and all tables/indexes if they do not exist."""
        if not self.schema_path.is_file():
            raise DatabaseError(f"Schema file not found: {self.schema_path}")
        script = self.schema_path.read_text(encoding="utf-8")
        try:
            with self.connect() as connection:
                connection.executescript(script)
                connection.execute(
                    "INSERT OR IGNORE INTO app_metadata (meta_key, meta_value) VALUES ('data_version', '0');"
                )
                connection.commit()
        except sqlite3.Error as error:
            self._log_db_error(error)
            raise DatabaseError(f"Could not create the database schema: {error}") from error
        if self.logger:
            self.logger.log_action("STARTUP", f"Schema ready at '{self.database_path.name}'.")

    # ------------------------------------------------- schema compatibility
    def observed_count_limit_state(self) -> str:
        """Report whether ``basket_items`` has the 1..1000 CHECK of the current schema.

        Returns ``SCHEMA_CURRENT``, ``SCHEMA_LEGACY`` (a database created by an
        earlier version of schema.sql, without the upper limit) or
        ``SCHEMA_MISSING`` (no basket_items table).
        """
        rows = self.fetch_all("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'basket_items';")
        if not rows or not rows[0]["sql"]:
            return SCHEMA_MISSING
        definition = " ".join(str(rows[0]["sql"]).split())
        return SCHEMA_CURRENT if _LIMIT_CHECK in definition else SCHEMA_LEGACY

    def migrate_observed_count_limit(self, backup_dir: Path | str) -> tuple[str, str]:
        """Rebuild a legacy ``basket_items`` table with the current CHECK, keeping every row.

        Returns ``(status, message)`` with status ``MIGRATION_NOT_NEEDED``,
        ``MIGRATION_DONE`` or ``MIGRATION_SKIPPED``. The data is never
        re-imported and no value is changed:

        1. if any stored ``observed_count`` is above 1000 nothing is changed
           (those rows would break the new CHECK) and a warning is returned;
        2. a backup copy of the database is written to ``backup_dir``;
        3. in ONE transaction the rows are copied into a table built from the
           current schema.sql definition, the old table is dropped, the new one
           renamed and its index recreated; row count, the sum of observed_count
           and the foreign keys are verified before the commit. Any failure
           rolls the whole transaction back and raises ``DatabaseError``.

        ``data_version`` is not changed because the stored data is the same.
        """
        if self.observed_count_limit_state() != SCHEMA_LEGACY:
            return MIGRATION_NOT_NEEDED, "Database schema is up to date."
        over = self.fetch_all(f"SELECT COUNT(*) AS n FROM basket_items WHERE observed_count > {MAX_COUNT};")
        if over[0]["n"]:
            message = (
                f"This database was created by an older schema without the observed_count <= {MAX_COUNT} "
                f"rule and {over[0]['n']} stored row(s) are above {MAX_COUNT}, so the schema was NOT upgraded. "
                "The data is unchanged and can still be read; new writes keep the limit in the application."
            )
            if self.logger:
                self.logger.log_warning("SCHEMA", message)
            return MIGRATION_SKIPPED, message
        create_sql, index_sql = self._basket_items_definition()
        backup = self.backup(backup_dir, "before_schema_upgrade")
        with self.transaction() as connection:
            before = connection.execute(
                "SELECT COUNT(*), COALESCE(SUM(observed_count), 0) FROM basket_items;"
            ).fetchone()
            connection.execute("DROP TABLE IF EXISTS basket_items_upgrade;")
            connection.execute(create_sql.replace("basket_items", "basket_items_upgrade", 1))
            connection.execute(
                "INSERT INTO basket_items_upgrade (transaction_id, item_id, observed_count) "
                "SELECT transaction_id, item_id, observed_count FROM basket_items;"
            )
            connection.execute("DROP TABLE basket_items;")
            connection.execute("ALTER TABLE basket_items_upgrade RENAME TO basket_items;")
            connection.execute(index_sql)
            after = connection.execute(
                "SELECT COUNT(*), COALESCE(SUM(observed_count), 0) FROM basket_items;"
            ).fetchone()
            violations = connection.execute("PRAGMA foreign_key_check(basket_items);").fetchall()
            if tuple(before) != tuple(after) or violations:
                raise DatabaseError(
                    f"Schema upgrade check failed (rows/sum before {tuple(before)}, after {tuple(after)}, "
                    f"foreign-key violations {len(violations)}); nothing was changed."
                )
        message = (
            f"Database schema upgraded: basket_items now enforces observed_count <= {MAX_COUNT} "
            f"({before[0]} rows kept unchanged; backup: {backup.name if backup else 'none'})."
        )
        if self.logger:
            self.logger.log_action("SCHEMA", message)
        return MIGRATION_DONE, message

    def _basket_items_definition(self) -> tuple[str, str]:
        """The CREATE TABLE and CREATE INDEX statements for basket_items from schema.sql."""
        script = self.schema_path.read_text(encoding="utf-8")
        table = re.search(r"CREATE TABLE IF NOT EXISTS basket_items \(.*?\n\);", script, re.DOTALL)
        index = re.search(
            r"CREATE INDEX IF NOT EXISTS idx_basket_items_item ON basket_items \(item_id\);", script
        )
        if not table or not index or _LIMIT_CHECK not in " ".join(table.group(0).split()):
            raise DatabaseError("schema.sql does not contain the expected basket_items definition.")
        return table.group(0).replace(" IF NOT EXISTS", "", 1), index.group(0)

    def database_exists(self) -> bool:
        """True when the database file exists and contains all expected tables."""
        if not self.database_path.exists():
            return False
        try:
            names = set(self.list_tables())
        except DatabaseError:
            return False
        return set(EXPECTED_TABLES).issubset(names)

    def list_tables(self) -> list[str]:
        """Return the names of the user tables in the database."""
        rows = self.fetch_all(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name;"
        )
        return [row["name"] for row in rows]

    def list_indexes(self) -> list[str]:
        """Return the names of the explicitly created indexes."""
        rows = self.fetch_all(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND name LIKE 'idx_%' ORDER BY name;"
        )
        return [row["name"] for row in rows]

    # ---------------------------------------------------------------- queries
    def fetch_all(self, sql: str, params: Sequence[Any] = ()) -> list[sqlite3.Row]:
        """Run a parameterised SELECT and return all rows."""
        try:
            with self.connect() as connection:
                return connection.execute(sql, tuple(params)).fetchall()
        except sqlite3.Error as error:
            self._log_db_error(error)
            raise DatabaseError(f"Query failed: {error}") from error

    def fetch_one(self, sql: str, params: Sequence[Any] = ()) -> sqlite3.Row | None:
        """Run a parameterised SELECT and return the first row (or ``None``)."""
        rows = self.fetch_all(sql, params)
        return rows[0] if rows else None

    def fetch_scalar(self, sql: str, params: Sequence[Any] = ()) -> Any:
        """Return the first column of the first row, or ``None``."""
        row = self.fetch_one(sql, params)
        return None if row is None else row[0]

    def query_dataframe(self, sql: str, params: Sequence[Any] = ()) -> pd.DataFrame:
        """Run a parameterised SELECT and return the result as a DataFrame."""
        try:
            with self.connect() as connection:
                return pd.read_sql_query(sql, connection, params=tuple(params))
        except (sqlite3.Error, pd.errors.DatabaseError) as error:
            self._log_db_error(error)
            raise DatabaseError(f"Query failed: {error}") from error

    def run_read_only_query(self, sql: str, row_limit: int = 1000) -> pd.DataFrame:
        """Run a user-written SELECT through a read-only connection.

        Four independent safeguards stop writes: a tokenising check that allows
        only one SELECT/WITH statement, a ``mode=ro`` connection,
        ``PRAGMA query_only`` and a SQLite authorizer that allows only read
        actions. The statement is run exactly as written. The result is capped
        at ``row_limit`` rows.
        """
        statement = self.validate_read_only_sql(sql)
        try:
            with self.connect_read_only() as connection:
                cursor = connection.execute(statement)
                columns = [description[0] for description in cursor.description or []]
                rows = cursor.fetchmany(row_limit)
        except sqlite3.Error as error:
            self._log_db_error(error)
            raise DatabaseError(f"Query failed: {error}") from error
        return pd.DataFrame([tuple(row) for row in rows], columns=columns)

    @staticmethod
    def validate_read_only_sql(sql: str) -> str:
        """Check a user query and return it unchanged (only surrounding spaces removed).

        Rules, applied to the SQL code outside literals and comments:
        exactly one statement (one optional trailing ``;``), the first keyword
        is SELECT or WITH, and no keyword that could change the database.
        Text inside strings is never checked or altered, so
        ``SELECT 'create'``, ``SELECT 'A;B'`` and ``SELECT 'A/*B*/C'`` are allowed.
        Raises ``DatabaseError`` otherwise.
        """
        statement = (sql or "").strip()
        code = _sql_code_only(statement).strip()
        if code.endswith(";"):
            code = code[:-1].rstrip()
        if not code:
            raise DatabaseError("Please enter a SQL query.")
        if ";" in code:
            raise DatabaseError("Only one SQL statement can be run at a time.")
        if not re.match(r"^(SELECT|WITH)\b", code, re.IGNORECASE):
            raise DatabaseError("Only read-only queries starting with SELECT or WITH are allowed.")
        if _FORBIDDEN_SQL_WORDS.search(code):
            raise DatabaseError("The query contains a keyword that could change the database.")
        return statement

    @staticmethod
    def load_named_queries(path: Path | str) -> list[dict[str, Any]]:
        """Parse ``example_queries.sql`` into a list of named queries.

        Each query begins with ``-- name:`` and an optional ``-- description:``
        line. ``read_only`` is True for SELECT/WITH statements only; the user
        interface offers only those queries for running.
        """
        file_path = Path(path)
        if not file_path.is_file():
            raise DatabaseError(f"Query file not found: {file_path.name}")
        queries: list[dict[str, Any]] = []
        current: dict[str, Any] | None = None
        for line in file_path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped.startswith("-- name:"):
                if current:
                    queries.append(current)
                current = {"name": stripped[len("-- name:") :].strip(), "description": "", "lines": []}
            elif current is not None and stripped.startswith("-- description:"):
                current["description"] = stripped[len("-- description:") :].strip()
            elif current is not None and stripped.startswith("-- ="):
                queries.append(current)
                current = None
            elif current is not None:
                current["lines"].append(line)
        if current:
            queries.append(current)

        result = []
        for query in queries:
            sql = "\n".join(query.pop("lines")).strip()
            try:
                DatabaseManager.validate_read_only_sql(sql)
                read_only = True
            except DatabaseError:
                read_only = False
            result.append({**query, "sql": sql, "read_only": read_only})
        return result

    # ------------------------------------------------------------ maintenance
    def table_counts(self) -> dict[str, int]:
        """Return the number of rows in each main table."""
        counts: dict[str, int] = {}
        for table in EXPECTED_TABLES:
            # Table names come from the fixed EXPECTED_TABLES tuple, never from users.
            counts[table] = int(self.fetch_scalar(f"SELECT COUNT(*) FROM {table};") or 0)
        return counts

    def integrity_report(self) -> dict[str, Any]:
        """Run SQLite's integrity and foreign-key checks."""
        integrity = self.fetch_scalar("PRAGMA integrity_check;")
        violations = self.fetch_all("PRAGMA foreign_key_check;")
        foreign_keys = self.fetch_scalar("PRAGMA foreign_keys;")
        return {
            "integrity_check": integrity,
            "foreign_key_violations": len(violations),
            "foreign_keys_enabled": bool(foreign_keys),
        }

    def backup(self, backup_dir: Path | str, label: str = "backup") -> Path | None:
        """Copy the database to a timestamped file with SQLite's backup API."""
        if not self.database_path.exists():
            return None
        folder = Path(backup_dir)
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        target = folder / f"{self.database_path.stem}_{label}_{stamp}.db"
        try:
            with self.connect() as source:
                destination = sqlite3.connect(target)
                try:
                    source.backup(destination)
                finally:
                    destination.close()
        except sqlite3.Error as error:
            self._log_db_error(error)
            raise DatabaseError(f"Backup failed: {error}") from error
        if self.logger:
            self.logger.log_action("DATA_IMPORT", f"Database backup created: {target.name}")
        return target

    def _log_db_error(self, error: BaseException) -> None:
        if self.logger:
            self.logger.log_error("DATABASE", error)
