"""Reusable, parameterised SQL for storing, searching and editing baskets."""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any

import pandas as pd

from src.activity_logger import ActivityLogger
from src.data_cleaner import CleaningResult
from src.database_manager import DatabaseManager
from src.query_filters import MATCHING_ITEMS, BasketFilter
from src.validators import (
    ValidationError,
    make_basket_id,
    normalise_item_name,
    to_iso,
    validate_member_number,
    MAX_OBSERVED_COUNT,
    validate_observed_count,
)


class RepositoryError(Exception):
    """Base class for problems reported by the repository."""


class RecordNotFoundError(RepositoryError):
    """The requested member, item or basket does not exist."""


class DuplicateRecordError(RepositoryError):
    """The record already exists and would be duplicated."""


class BasketConflictError(RepositoryError):
    """A change would collide with another existing basket."""


class BasketRepository:
    """Data-access layer: every SQL statement that changes or reads baskets.

    The repository validates input, runs parameterised SQL inside
    transactions and increases ``data_version`` after each successful write so
    that cached analytics are refreshed.
    """

    def __init__(self, database: DatabaseManager, logger: ActivityLogger | None = None) -> None:
        self.db = database
        self.logger = logger

    # =========================================================== metadata
    def data_version(self) -> int:
        """Number that changes whenever data is imported or edited."""
        value = self.db.fetch_scalar("SELECT meta_value FROM app_metadata WHERE meta_key = 'data_version';")
        return int(value) if value is not None else 0

    def get_metadata(self, key: str, default: str | None = None) -> str | None:
        """Read one value from ``app_metadata``."""
        value = self.db.fetch_scalar("SELECT meta_value FROM app_metadata WHERE meta_key = ?;", (key,))
        return default if value is None else str(value)

    @staticmethod
    def _set_metadata(connection: sqlite3.Connection, key: str, value: str) -> None:
        connection.execute(
            "INSERT INTO app_metadata (meta_key, meta_value) VALUES (?, ?) "
            "ON CONFLICT(meta_key) DO UPDATE SET meta_value = excluded.meta_value;",
            (key, value),
        )

    @classmethod
    def _bump_version(cls, connection: sqlite3.Connection) -> None:
        """Increase ``data_version`` and mark the database as initialised.

        Every successful write (import or CRUD) goes through this method inside
        its own transaction, so the ``initialised`` flag is committed or rolled
        back together with the change itself.
        """
        connection.execute(
            "INSERT INTO app_metadata (meta_key, meta_value) VALUES ('data_version', '1') "
            "ON CONFLICT(meta_key) DO UPDATE SET "
            "meta_value = CAST(CAST(meta_value AS INTEGER) + 1 AS TEXT);"
        )
        cls._set_metadata(connection, "initialised", "1")

    def is_populated(self) -> bool:
        """True when at least one basket item is stored."""
        return bool(self.db.fetch_scalar("SELECT EXISTS (SELECT 1 FROM basket_items);"))

    def is_initialised(self) -> bool:
        """True once data has been imported (or edited) at least once.

        An initialised database may be empty because the user deleted every
        basket; such a database must not be refilled automatically at startup.
        A database counts as initialised when the ``initialised`` flag is set or
        when ``import_history`` has a row (databases created by older versions).
        """
        return bool(
            self.db.fetch_scalar(
                "SELECT EXISTS (SELECT 1 FROM app_metadata WHERE meta_key = 'initialised' AND meta_value = '1') "
                "OR EXISTS (SELECT 1 FROM import_history);"
            )
        )

    def last_import(self) -> dict[str, Any] | None:
        """Details of the most recent import, or ``None``."""
        row = self.db.fetch_one("SELECT * FROM import_history ORDER BY import_id DESC LIMIT 1;")
        return dict(row) if row else None

    # ============================================================= import
    def import_cleaned_data(
        self,
        result: CleaningResult,
        source_name: str,
        source_sha256: str,
    ) -> dict[str, int]:
        """Replace all basket data with a cleaned dataset in ONE transaction.

        Import always *replaces* existing data rather than appending to it, so
        importing the same file twice gives exactly the same database. If any
        insert fails, the whole import is rolled back and the previous data is
        kept. Callers should create a backup first when user edits may exist.
        """
        basket_items = result.basket_items
        if basket_items.empty:
            raise ValidationError("The cleaned dataset has no valid records to import.")
        too_large = basket_items.loc[basket_items["observed_count"] > MAX_OBSERVED_COUNT]
        if not too_large.empty:
            first = too_large.iloc[0]
            raise ValidationError(
                f"{len(too_large)} basket item(s) would have observed_count above the limit of "
                f"{MAX_OBSERVED_COUNT} (for example '{first['item_name']}' in {first['basket_id']} = "
                f"{int(first['observed_count'])}). The import was not started and the database is unchanged."
            )

        members = sorted(int(m) for m in basket_items["member_id"].unique())
        item_names = sorted(basket_items["item_name"].unique())
        baskets = (
            basket_items[["basket_id", "member_id", "transaction_date"]]
            .drop_duplicates()
            .sort_values("basket_id")
        )

        with self.db.transaction() as connection:
            connection.execute("DELETE FROM basket_items;")
            connection.execute("DELETE FROM transactions;")
            connection.execute("DELETE FROM items;")
            connection.execute("DELETE FROM members;")
            # Restart item numbering so a re-import produces identical item IDs.
            connection.execute("DELETE FROM sqlite_sequence WHERE name = 'items';")

            connection.executemany("INSERT INTO members (member_id) VALUES (?);", [(m,) for m in members])
            connection.executemany(
                "INSERT INTO items (item_name) VALUES (?);", [(name,) for name in item_names]
            )
            item_ids = {
                row["item_name"]: row["item_id"]
                for row in connection.execute("SELECT item_id, item_name FROM items;")
            }
            connection.executemany(
                "INSERT INTO transactions (transaction_id, member_id, transaction_date) VALUES (?, ?, ?);",
                [
                    (row.basket_id, int(row.member_id), row.transaction_date)
                    for row in baskets.itertuples(index=False)
                ],
            )
            connection.executemany(
                "INSERT INTO basket_items (transaction_id, item_id, observed_count) VALUES (?, ?, ?);",
                [
                    (row.basket_id, item_ids[row.item_name], int(row.observed_count))
                    for row in basket_items.itertuples(index=False)
                ],
            )
            report = result.report
            connection.execute(
                "INSERT INTO import_history (imported_at, source_name, source_sha256, duplicate_mode, "
                "raw_records, retained_records, rejected_records) VALUES (?, ?, ?, ?, ?, ?, ?);",
                (
                    datetime.now().isoformat(timespec="seconds"),
                    source_name,
                    source_sha256,
                    report["duplicate_mode"],
                    int(report["raw_records"]),
                    int(report["retained_records"]),
                    int(report["rejected_records"]),
                ),
            )
            self._set_metadata(connection, "duplicate_mode", report["duplicate_mode"])
            self._set_metadata(connection, "source_name", source_name)
            self._bump_version(connection)

        summary = {
            "members": len(members),
            "items": len(item_names),
            "transactions": len(baskets),
            "basket_items": len(basket_items),
            "observed_records": int(basket_items["observed_count"].sum()),
        }
        self._log("DATA_IMPORT", f"Imported '{source_name}' ({report['duplicate_mode']} mode): {summary}")
        return summary

    # ============================================================ members
    def member_exists(self, member_id: object) -> bool:
        member = validate_member_number(member_id)
        return bool(
            self.db.fetch_scalar("SELECT EXISTS (SELECT 1 FROM members WHERE member_id = ?);", (member,))
        )

    def add_member(self, member_id: object) -> int:
        """CREATE a new member. Raises ``DuplicateRecordError`` if it exists."""
        member = validate_member_number(member_id)
        if self.member_exists(member):
            raise DuplicateRecordError(f"Member {member} already exists.")
        with self.db.transaction() as connection:
            connection.execute("INSERT INTO members (member_id) VALUES (?);", (member,))
            self._bump_version(connection)
        self._log("CRUD_CREATE", f"Created member {member}.")
        return member

    def list_member_ids(self) -> list[int]:
        rows = self.db.fetch_all("SELECT member_id FROM members ORDER BY member_id;")
        return [int(row["member_id"]) for row in rows]

    # ============================================================== items
    def get_item_id(self, item_name: object) -> int | None:
        name = normalise_item_name(item_name)
        value = self.db.fetch_scalar("SELECT item_id FROM items WHERE item_name = ?;", (name,))
        return None if value is None else int(value)

    def add_item(self, item_name: object) -> int:
        """CREATE a new catalogue item. Raises ``DuplicateRecordError`` if it exists."""
        name = normalise_item_name(item_name)
        if self.get_item_id(name) is not None:
            raise DuplicateRecordError(f"Item '{name}' already exists.")
        with self.db.transaction() as connection:
            cursor = connection.execute("INSERT INTO items (item_name) VALUES (?);", (name,))
            item_id = int(cursor.lastrowid)
            self._bump_version(connection)
        self._log("CRUD_CREATE", f"Created item '{name}' (item_id={item_id}).")
        return item_id

    def list_item_names(self, purchased_only: bool = False) -> list[str]:
        """All item names (optionally only those present in at least one basket)."""
        if purchased_only:
            sql = (
                "SELECT DISTINCT i.item_name FROM items AS i "
                "JOIN basket_items AS bi ON bi.item_id = i.item_id ORDER BY i.item_name;"
            )
        else:
            sql = "SELECT item_name FROM items ORDER BY item_name;"
        return [row["item_name"] for row in self.db.fetch_all(sql)]

    def search_item_names(self, keyword: str, limit: int = 50) -> pd.DataFrame:
        """Items whose name contains ``keyword`` (case-insensitive, wildcards escaped)."""
        text = (keyword or "").strip().lower()
        escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return self.db.query_dataframe(
            """
            SELECT i.item_name,
                   COUNT(bi.transaction_id)          AS baskets_containing,
                   COALESCE(SUM(bi.observed_count), 0) AS purchase_records
            FROM items AS i
            LEFT JOIN basket_items AS bi ON bi.item_id = i.item_id
            WHERE i.item_name LIKE ? ESCAPE '\\'
            GROUP BY i.item_id, i.item_name
            ORDER BY purchase_records DESC, i.item_name ASC
            LIMIT ?;
            """,
            (f"%{escaped}%", int(limit)),
        )

    def _require_item_id(self, connection: sqlite3.Connection, name: str, create: bool) -> int:
        row = connection.execute("SELECT item_id FROM items WHERE item_name = ?;", (name,)).fetchone()
        if row:
            return int(row["item_id"])
        if not create:
            raise RecordNotFoundError(
                f"Item '{name}' does not exist. Add it as a new item first or tick 'create item'."
            )
        cursor = connection.execute("INSERT INTO items (item_name) VALUES (?);", (name,))
        self._log("CRUD_CREATE", f"Created item '{name}' while editing a basket.")
        return int(cursor.lastrowid)

    @staticmethod
    def _require_member(connection: sqlite3.Connection, member: int, create: bool) -> None:
        exists = connection.execute("SELECT 1 FROM members WHERE member_id = ?;", (member,)).fetchone()
        if exists:
            return
        if not create:
            raise RecordNotFoundError(
                f"Member {member} does not exist. Create the member first or tick 'create member'."
            )
        connection.execute("INSERT INTO members (member_id) VALUES (?);", (member,))

    @staticmethod
    def _require_basket(connection: sqlite3.Connection, basket_id: str) -> sqlite3.Row:
        row = connection.execute(
            "SELECT transaction_id, member_id, transaction_date FROM transactions WHERE transaction_id = ?;",
            (basket_id,),
        ).fetchone()
        if row is None:
            raise RecordNotFoundError(f"Basket '{basket_id}' does not exist.")
        return row

    # ============================================================ baskets
    def basket_exists(self, basket_id: str) -> bool:
        return bool(
            self.db.fetch_scalar(
                "SELECT EXISTS (SELECT 1 FROM transactions WHERE transaction_id = ?);",
                ((basket_id or "").strip(),),
            )
        )

    def get_basket(self, basket_id: str) -> tuple[dict[str, Any], pd.DataFrame]:
        """READ one basket: its header and its items."""
        basket_id = (basket_id or "").strip()
        header = self.db.fetch_one(
            """
            SELECT t.transaction_id, t.member_id, t.transaction_date,
                   COUNT(bi.item_id)                    AS distinct_items,
                   COALESCE(SUM(bi.observed_count), 0)  AS basket_size
            FROM transactions AS t
            LEFT JOIN basket_items AS bi ON bi.transaction_id = t.transaction_id
            WHERE t.transaction_id = ?
            GROUP BY t.transaction_id, t.member_id, t.transaction_date;
            """,
            (basket_id,),
        )
        if header is None:
            raise RecordNotFoundError(f"Basket '{basket_id}' does not exist.")
        items = self.db.query_dataframe(
            """
            SELECT i.item_name, bi.observed_count
            FROM basket_items AS bi
            JOIN items AS i ON i.item_id = bi.item_id
            WHERE bi.transaction_id = ?
            ORDER BY i.item_name;
            """,
            (basket_id,),
        )
        self._log("CRUD_READ", f"Viewed basket {basket_id}.")
        return dict(header), items

    def create_basket(
        self,
        member_id: object,
        transaction_date: object,
        item_name: object,
        observed_count: object = 1,
        create_member: bool = False,
        create_item: bool = False,
    ) -> str:
        """CREATE a basket for a member and date together with its first item.

        A basket is always created with at least one item so that the database
        never contains empty baskets.
        """
        member = validate_member_number(member_id)
        iso_date = to_iso(transaction_date)
        name = normalise_item_name(item_name)
        count = validate_observed_count(observed_count)
        basket_id = make_basket_id(member, iso_date)
        with self.db.transaction() as connection:
            existing = connection.execute(
                "SELECT 1 FROM transactions WHERE transaction_id = ?;", (basket_id,)
            ).fetchone()
            if existing:
                raise DuplicateRecordError(
                    f"Member {member} already has a basket on {iso_date} ({basket_id}). "
                    "Add the item to that basket instead."
                )
            self._require_member(connection, member, create_member)
            item_id = self._require_item_id(connection, name, create_item)
            connection.execute(
                "INSERT INTO transactions (transaction_id, member_id, transaction_date) VALUES (?, ?, ?);",
                (basket_id, member, iso_date),
            )
            connection.execute(
                "INSERT INTO basket_items (transaction_id, item_id, observed_count) VALUES (?, ?, ?);",
                (basket_id, item_id, count),
            )
            self._bump_version(connection)
        self._log("CRUD_CREATE", f"Created basket {basket_id} with 1 item (count={count}).")
        return basket_id

    def add_item_to_basket(
        self, basket_id: str, item_name: object, observed_count: object = 1, create_item: bool = False
    ) -> None:
        """CREATE a basket item row in an existing basket."""
        basket_id = (basket_id or "").strip()
        name = normalise_item_name(item_name)
        count = validate_observed_count(observed_count)
        with self.db.transaction() as connection:
            self._require_basket(connection, basket_id)
            item_id = self._require_item_id(connection, name, create_item)
            already = connection.execute(
                "SELECT observed_count FROM basket_items WHERE transaction_id = ? AND item_id = ?;",
                (basket_id, item_id),
            ).fetchone()
            if already:
                raise DuplicateRecordError(
                    f"'{name}' is already in basket {basket_id} (observed_count="
                    f"{already['observed_count']}). Use Update to change its count."
                )
            connection.execute(
                "INSERT INTO basket_items (transaction_id, item_id, observed_count) VALUES (?, ?, ?);",
                (basket_id, item_id, count),
            )
            self._bump_version(connection)
        self._log("CRUD_CREATE", f"Added '{name}' to basket {basket_id} (count={count}).")

    def update_observed_count(self, basket_id: str, item_name: object, observed_count: object) -> None:
        """UPDATE the observed_count of one item in one basket."""
        basket_id = (basket_id or "").strip()
        name = normalise_item_name(item_name)
        count = validate_observed_count(observed_count)
        with self.db.transaction() as connection:
            self._require_basket(connection, basket_id)
            cursor = connection.execute(
                """
                UPDATE basket_items
                SET observed_count = ?
                WHERE transaction_id = ?
                  AND item_id = (SELECT item_id FROM items WHERE item_name = ?);
                """,
                (count, basket_id, name),
            )
            if cursor.rowcount == 0:
                raise RecordNotFoundError(f"'{name}' is not in basket {basket_id}.")
            self._bump_version(connection)
        self._log("CRUD_UPDATE", f"Set count of '{name}' in {basket_id} to {count}.")

    def replace_basket_item(
        self,
        basket_id: str,
        old_item_name: object,
        new_item_name: object,
        merge_if_present: bool = False,
        create_item: bool = False,
    ) -> None:
        """UPDATE one basket row so it refers to a different item.

        Only this basket changes; the item's name in the catalogue (and in every
        other basket) is untouched. If the new item is already in the basket,
        the change is refused unless ``merge_if_present`` is True, in which case
        the two observed counts are added together.
        """
        basket_id = (basket_id or "").strip()
        old_name = normalise_item_name(old_item_name)
        new_name = normalise_item_name(new_item_name)
        if old_name == new_name:
            raise ValidationError("The new item is the same as the current item.")
        with self.db.transaction() as connection:
            self._require_basket(connection, basket_id)
            old_row = connection.execute(
                """
                SELECT bi.item_id, bi.observed_count FROM basket_items AS bi
                JOIN items AS i ON i.item_id = bi.item_id
                WHERE bi.transaction_id = ? AND i.item_name = ?;
                """,
                (basket_id, old_name),
            ).fetchone()
            if old_row is None:
                raise RecordNotFoundError(f"'{old_name}' is not in basket {basket_id}.")
            new_item_id = self._require_item_id(connection, new_name, create_item)
            clash = connection.execute(
                "SELECT observed_count FROM basket_items WHERE transaction_id = ? AND item_id = ?;",
                (basket_id, new_item_id),
            ).fetchone()
            if clash and not merge_if_present:
                raise BasketConflictError(
                    f"'{new_name}' is already in basket {basket_id}. Tick 'merge counts' to combine them."
                )
            if clash:
                merged = int(clash["observed_count"]) + int(old_row["observed_count"])
                if merged > MAX_OBSERVED_COUNT:
                    # Raised inside the transaction, so nothing is changed.
                    raise ValidationError(
                        f"Merging would give '{new_name}' an observed_count of {merged} in basket {basket_id}, "
                        f"above the limit of {MAX_OBSERVED_COUNT}. Nothing was changed."
                    )
                connection.execute(
                    "UPDATE basket_items SET observed_count = observed_count + ? "
                    "WHERE transaction_id = ? AND item_id = ?;",
                    (int(old_row["observed_count"]), basket_id, new_item_id),
                )
                connection.execute(
                    "DELETE FROM basket_items WHERE transaction_id = ? AND item_id = ?;",
                    (basket_id, int(old_row["item_id"])),
                )
            else:
                connection.execute(
                    "UPDATE basket_items SET item_id = ? WHERE transaction_id = ? AND item_id = ?;",
                    (new_item_id, basket_id, int(old_row["item_id"])),
                )
            self._bump_version(connection)
        self._log(
            "CRUD_UPDATE", f"Replaced '{old_name}' with '{new_name}' in {basket_id} (merged={bool(clash)})."
        )

    def move_basket(
        self,
        basket_id: str,
        new_member_id: object,
        new_date: object,
        merge_if_conflict: bool = False,
        create_member: bool = False,
    ) -> str:
        """UPDATE the member and/or date of one basket and return its new ID.

        Because the basket ID is built from member and date, the ID changes as
        well; ``ON UPDATE CASCADE`` moves the basket's items with it. If another
        basket already exists for the new member and date, the change is
        refused unless ``merge_if_conflict`` is True; then the items are merged
        into the existing basket (counts added) and the old basket is removed.
        """
        basket_id = (basket_id or "").strip()
        member = validate_member_number(new_member_id)
        iso_date = to_iso(new_date)
        new_id = make_basket_id(member, iso_date)
        with self.db.transaction() as connection:
            self._require_basket(connection, basket_id)
            if new_id == basket_id:
                raise ValidationError("The new member and date are the same as the current ones.")
            self._require_member(connection, member, create_member)
            target = connection.execute(
                "SELECT 1 FROM transactions WHERE transaction_id = ?;", (new_id,)
            ).fetchone()
            if target and not merge_if_conflict:
                raise BasketConflictError(
                    f"Basket {new_id} already exists for member {member} on {iso_date}. "
                    "Tick 'merge baskets' to combine them, or choose another member/date."
                )
            if target:
                # Check the limit before changing anything: the largest merged
                # count of an item present in both baskets.
                over = connection.execute(
                    """
                    SELECT i.item_name, s.observed_count + t.observed_count AS merged
                    FROM basket_items AS s
                    JOIN basket_items AS t ON t.item_id = s.item_id AND t.transaction_id = ?
                    JOIN items AS i ON i.item_id = s.item_id
                    WHERE s.transaction_id = ? AND s.observed_count + t.observed_count > ?
                    ORDER BY merged DESC, i.item_name LIMIT 1;
                    """,
                    (new_id, basket_id, MAX_OBSERVED_COUNT),
                ).fetchone()
                if over:
                    raise ValidationError(
                        f"Merging would give '{over['item_name']}' an observed_count of {over['merged']} in "
                        f"basket {new_id}, above the limit of {MAX_OBSERVED_COUNT}. Nothing was changed."
                    )
                # Merge: add counts for shared items, move the other items, then
                # delete the now-empty source basket.
                connection.execute(
                    """
                    UPDATE basket_items AS target_row
                    SET observed_count = observed_count + (
                        SELECT source_row.observed_count FROM basket_items AS source_row
                        WHERE source_row.transaction_id = ? AND source_row.item_id = target_row.item_id)
                    WHERE target_row.transaction_id = ?
                      AND target_row.item_id IN (SELECT item_id FROM basket_items WHERE transaction_id = ?);
                    """,
                    (basket_id, new_id, basket_id),
                )
                connection.execute(
                    """
                    UPDATE basket_items SET transaction_id = ?
                    WHERE transaction_id = ?
                      AND item_id NOT IN (SELECT item_id FROM basket_items WHERE transaction_id = ?);
                    """,
                    (new_id, basket_id, new_id),
                )
                connection.execute("DELETE FROM transactions WHERE transaction_id = ?;", (basket_id,))
            else:
                connection.execute(
                    "UPDATE transactions SET transaction_id = ?, member_id = ?, transaction_date = ? "
                    "WHERE transaction_id = ?;",
                    (new_id, member, iso_date, basket_id),
                )
            self._bump_version(connection)
        self._log("CRUD_UPDATE", f"Moved basket {basket_id} to {new_id} (merged={bool(target)}).")
        return new_id

    def delete_basket_item(self, basket_id: str, item_name: object) -> dict[str, Any]:
        """DELETE one item from a basket.

        If it was the basket's last item, the basket itself is deleted in the
        same transaction so no empty basket is left behind.
        """
        basket_id = (basket_id or "").strip()
        name = normalise_item_name(item_name)
        with self.db.transaction() as connection:
            self._require_basket(connection, basket_id)
            cursor = connection.execute(
                """
                DELETE FROM basket_items
                WHERE transaction_id = ?
                  AND item_id = (SELECT item_id FROM items WHERE item_name = ?);
                """,
                (basket_id, name),
            )
            if cursor.rowcount == 0:
                raise RecordNotFoundError(f"'{name}' is not in basket {basket_id}.")
            remaining = connection.execute(
                "SELECT COUNT(*) FROM basket_items WHERE transaction_id = ?;", (basket_id,)
            ).fetchone()[0]
            basket_deleted = remaining == 0
            if basket_deleted:
                connection.execute("DELETE FROM transactions WHERE transaction_id = ?;", (basket_id,))
            self._bump_version(connection)
        self._log(
            "CRUD_DELETE",
            f"Deleted '{name}' from {basket_id}"
            + (" and removed the now-empty basket." if basket_deleted else "."),
        )
        return {"basket_deleted": basket_deleted, "remaining_items": int(remaining)}

    def delete_basket(self, basket_id: str) -> int:
        """DELETE a whole basket; its items are removed by ``ON DELETE CASCADE``.

        Returns the number of item rows that were removed with the basket.
        """
        basket_id = (basket_id or "").strip()
        with self.db.transaction() as connection:
            self._require_basket(connection, basket_id)
            item_rows = connection.execute(
                "SELECT COUNT(*) FROM basket_items WHERE transaction_id = ?;", (basket_id,)
            ).fetchone()[0]
            connection.execute("DELETE FROM transactions WHERE transaction_id = ?;", (basket_id,))
            self._bump_version(connection)
        self._log("CRUD_DELETE", f"Deleted basket {basket_id} ({item_rows} item rows).")
        return int(item_rows)

    # ============================================================= search
    def search_records(
        self, basket_filter: BasketFilter | None = None, limit: int | None = None
    ) -> pd.DataFrame:
        """READ basket-item rows that match a filter.

        With ``item_scope = full_basket`` (default) every item of each matching
        basket is returned. With ``matching_items`` only the rows of the chosen
        item are returned.
        """
        flt = (basket_filter or BasketFilter()).validated()
        scope_sql, params = flt.scope_cte()
        item_condition = ""
        if flt.item_name and flt.item_scope == MATCHING_ITEMS:
            item_condition = "WHERE i.item_name = ?"
            params = [*params, flt.item_name]
        limit_clause = ""
        if limit is not None:
            limit_clause = "LIMIT ?"
            params = [*params, int(limit)]
        sql = scope_sql + f"""
            SELECT t.transaction_id AS basket_id,
                   t.member_id,
                   t.transaction_date,
                   i.item_name,
                   bi.observed_count,
                   bs.basket_size,
                   bs.distinct_items
            FROM scope AS s
            JOIN transactions AS t  ON t.transaction_id = s.transaction_id
            JOIN basket_sizes AS bs ON bs.transaction_id = s.transaction_id
            JOIN basket_items AS bi ON bi.transaction_id = s.transaction_id
            JOIN items AS i         ON i.item_id = bi.item_id
            {item_condition}
            ORDER BY t.transaction_date, t.member_id, i.item_name
            {limit_clause};
            """
        frame = self.db.query_dataframe(sql, params)
        self._log("FILTER", f"Record search [{'; '.join(flt.describe())}] returned {len(frame)} rows.")
        return frame

    def search_baskets(
        self, basket_filter: BasketFilter | None = None, limit: int | None = None
    ) -> pd.DataFrame:
        """READ one row per basket that matches a filter."""
        flt = (basket_filter or BasketFilter()).validated()
        scope_sql, params = flt.scope_cte()
        limit_clause = ""
        if limit is not None:
            limit_clause = "LIMIT ?"
            params = [*params, int(limit)]
        sql = scope_sql + f"""
            SELECT t.transaction_id AS basket_id, t.member_id, t.transaction_date,
                   bs.basket_size, bs.distinct_items
            FROM scope AS s
            JOIN transactions AS t  ON t.transaction_id = s.transaction_id
            JOIN basket_sizes AS bs ON bs.transaction_id = s.transaction_id
            ORDER BY t.transaction_date, t.member_id
            {limit_clause};
            """
        return self.db.query_dataframe(sql, params)

    def date_bounds(self) -> tuple[str | None, str | None]:
        """Earliest and latest basket dates currently stored."""
        row = self.db.fetch_one(
            "SELECT MIN(transaction_date) AS first, MAX(transaction_date) AS last FROM transactions;"
        )
        if row is None:
            return None, None
        return row["first"], row["last"]

    def available_years(self) -> list[int]:
        rows = self.db.fetch_all(
            "SELECT DISTINCT CAST(strftime('%Y', transaction_date) AS INTEGER) AS year "
            "FROM transactions ORDER BY year;"
        )
        return [int(row["year"]) for row in rows]

    # ============================================================ logging
    def _log(self, action: str, message: str) -> None:
        if self.logger:
            self.logger.log_action(action, message)
