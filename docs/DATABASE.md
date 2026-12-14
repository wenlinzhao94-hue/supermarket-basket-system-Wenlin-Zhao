# Database Design and SQL

Database: SQLite file `database/supermarket.db`, created from `database/schema.sql` by
`DatabaseManager.initialise_schema()`. Every connection runs `PRAGMA foreign_keys = ON`.

## 1. Entity-relationship diagram

```mermaid
erDiagram
    members ||--o{ transactions : "makes"
    transactions ||--|{ basket_items : "contains"
    items ||--o{ basket_items : "appears in"

    members {
        INTEGER member_id PK "original Member_number, CHECK > 0 (max 2^63-1)"
    }
    items {
        INTEGER item_id PK "AUTOINCREMENT"
        TEXT item_name UK "NOT NULL, lower-case, trimmed, 1-100 chars"
    }
    transactions {
        TEXT transaction_id PK "basket ID, e.g. B1808-20150721"
        INTEGER member_id FK "NOT NULL -> members"
        TEXT transaction_date "NOT NULL, valid ISO date"
    }
    basket_items {
        TEXT transaction_id PK, FK "-> transactions (CASCADE)"
        INTEGER item_id PK, FK "-> items (RESTRICT)"
        INTEGER observed_count "NOT NULL, integer 1..1000"
    }
```

Supporting tables (not part of the basket model): `import_history` (audit trail of imports:
time, source name, SHA-256 of the file, duplicate mode, record counts) and `app_metadata`
(key/value: `data_version`, `duplicate_mode`, `source_name`).

Text version for drawing the ERD by hand:

* `members` 1 — 0..* `transactions` via `transactions.member_id` (a member may have no baskets, e.g. a newly created member).
* `transactions` 1 — 1..* `basket_items` via `basket_items.transaction_id` (the application never leaves an empty basket).
* `items` 1 — 0..* `basket_items` via `basket_items.item_id` (a catalogue item may be in no basket).
* `basket_items` is the associative entity for the many-to-many relationship between baskets and items.

## 2. Constraints

| Table | Constraint | Purpose |
|---|---|---|
| members | `PRIMARY KEY (member_id)`, `CHECK (member_id > 0)` | One row per member; keeps the original number. |
| items | `PRIMARY KEY (item_id)`, `UNIQUE`, `NOT NULL`, `CHECK (trimmed, lower-case, ≤ 100 chars)` | One row per standardised item name. |
| transactions | `PRIMARY KEY (transaction_id)` | Stable basket ID. |
| transactions | `FOREIGN KEY member_id → members ON DELETE RESTRICT` | A member with baskets cannot be deleted. |
| transactions | `UNIQUE (member_id, transaction_date)` | One basket per member per day. |
| transactions | `CHECK (date GLOB 'NNNN-NN-NN' AND date(d) IS NOT NULL AND date(d) = d)` | Only real ISO dates (2015-02-30 is refused). |
| transactions | `CHECK (transaction_id = 'B' ‖ member_id ‖ '-' ‖ replace(date,'-',''))` | The ID can never disagree with its member and date. |
| basket_items | `PRIMARY KEY (transaction_id, item_id)` | An item appears once per basket (repeats go into `observed_count`). |
| basket_items | `FK transaction_id → transactions ON UPDATE CASCADE ON DELETE CASCADE` | Moving a basket moves its items; deleting a basket deletes its items (no orphans). |
| basket_items | `FK item_id → items ON DELETE RESTRICT` | An item in use cannot be deleted. |
| basket_items | `CHECK (typeof(observed_count) = 'integer' AND observed_count > 0 AND observed_count <= 1000)` | Whole numbers from 1 to 1000 only (SQLite would otherwise accept 1.5 or '2'). The limit is **global**: it holds for typed values, imported aggregates and merged rows. `BasketRepository` checks merges *before* changing anything and raises an English `ValidationError` (DB-33…38); the CHECK is the final safeguard (DB-37). Databases created before this rule are upgraded at start-up (backup, one transaction, rows verified, rollback on failure, no re-import; MIG-01…05, README §6.1); if such a database already holds a count above 1000 it is left unchanged with a warning, and the Python checks still apply. |

## 3. Indexes

| Access path | Index used (verified with `EXPLAIN QUERY PLAN`) |
|---|---|
| `transactions WHERE member_id = ?` | `sqlite_autoindex_transactions_2` (from `UNIQUE(member_id, transaction_date)`) – no extra index needed |
| `transactions WHERE transaction_date BETWEEN ? AND ?` | `idx_transactions_date` (created) |
| `basket_items WHERE item_id = ?` | `idx_basket_items_item` (created) |
| `basket_items WHERE transaction_id = ?` | primary key `(transaction_id, item_id)` – no extra index needed |
| `items WHERE item_name = ?` | `UNIQUE` index on `item_name` – no extra index needed |

Only two indexes are created because every other access path is already covered by a primary-key
or unique index; duplicate indexes would only slow down inserts.

## 4. Normalisation

* **1NF** – every column holds one value; a basket's items are rows in `basket_items`, not a list.
* **2NF** – in `basket_items` (key `transaction_id, item_id`), `observed_count` depends on the whole
  key. Item names live in `items`, member/date live in `transactions`, so nothing depends on part
  of the key.
* **3NF (and BCNF)** – `transactions` has two candidate keys, `transaction_id` and
  `(member_id, transaction_date)`; every determinant is a candidate key. The ID is derived from
  the other candidate key, and the CHECK constraint makes that derivation impossible to break,
  so it introduces no update anomaly.
* No derived totals (basket size, item counts) are stored; they are computed with SQL, so
  statistics can never become out of date after CRUD changes.

## 5. Import

`BasketRepository.import_cleaned_data()` runs in **one** `BEGIN IMMEDIATE … COMMIT` transaction:
`DELETE` the four basket tables → `executemany INSERT` members, items, transactions, basket_items
→ `INSERT` an `import_history` row → update `app_metadata`. Any error rolls everything back and
the previous data stays (test DB-08). Import always *replaces*, so importing the same file twice
gives the same database (test DB-07). Before a re-import the UI asks for confirmation and
`SystemServices.import_prepared()` saves a backup with SQLite's backup API. An import whose
aggregated `observed_count` would exceed 1000 is refused before the transaction starts (DB-38).

### 5.1 Initialisation state

`app_metadata` holds `initialised = '1'`, written by `_bump_version()` inside the same transaction
as every import or CRUD change, so it is committed or rolled back with the data.
`BasketRepository.is_initialised()` is true when that flag is set **or** `import_history` has a row
(databases from the earlier version). `SystemServices.initialise()` uses it at every start:

| `startup_state` | Condition | Action |
|---|---|---|
| `existing_data` | basket rows exist | open unchanged |
| `empty_after_user_deletion` | no basket rows, initialised | stay empty, explain (no automatic re-import) |
| `first_run_import` | no basket rows, never initialised, default CSV present | import once in one transaction |
| `first_run_import_failed` | the first import raised an error | rolled back; still uninitialised; message shown |
| `default_csv_missing` / `empty_no_auto_import` | no CSV / auto import disabled | stay empty |

Tests INIT-01…08 and UI-14.

## 6. Important SQL (all values passed as `?` parameters)

**Filter scope CTE** (`BasketFilter.scope_cte`, used by every analysis):

```sql
WITH basket_sizes AS (
    SELECT transaction_id, SUM(observed_count) AS basket_size, COUNT(*) AS distinct_items
    FROM basket_items GROUP BY transaction_id
),
scope AS (
    SELECT t.transaction_id
    FROM transactions AS t
    JOIN basket_sizes AS bs ON bs.transaction_id = t.transaction_id
    WHERE t.member_id = ? AND t.transaction_date BETWEEN ? AND ?
      AND CAST(strftime('%m', t.transaction_date) AS INTEGER) = ?
      AND bs.basket_size >= ?
      AND t.transaction_id IN (SELECT fbi.transaction_id FROM basket_items fbi
                               JOIN items fi ON fi.item_id = fbi.item_id WHERE fi.item_name = ?)
)
```
Only the conditions the user set are included. The item condition keeps **whole baskets**
containing the item, so co-occurrence is not broken; the record table can optionally show only
the matching item rows (clearly labelled).

**Item popularity** (`BasketAnalytics.item_popularity`):

```sql
... , scope_total AS (SELECT COUNT(*) AS basket_total FROM scope)
SELECT i.item_name,
       SUM(bi.observed_count)            AS purchase_records,
       COUNT(DISTINCT bi.transaction_id) AS baskets_containing,
       ROUND(100.0 * COUNT(DISTINCT bi.transaction_id) / st.basket_total, 2) AS basket_percentage
FROM scope s JOIN basket_items bi ON bi.transaction_id = s.transaction_id
JOIN items i ON i.item_id = bi.item_id CROSS JOIN scope_total st
GROUP BY i.item_id, i.item_name, st.basket_total
ORDER BY purchase_records DESC, item_name ASC   -- stable tie-break
LIMIT ?;
```

**Repeat purchases** (`HAVING`): `GROUP BY t.member_id, i.item_id HAVING COUNT(DISTINCT t.transaction_date) >= ?`.

**Item pairs cross-check** (self-join): `JOIN basket_items b ON b.transaction_id = a.transaction_id AND a.item_id < b.item_id`
– `<` removes self-pairs and mirrored duplicates. Its 6,260 pairs and counts equal the graph edges exactly.

**CRUD** (`BasketRepository`):

| Operation | SQL |
|---|---|
| Create member | `INSERT INTO members (member_id) VALUES (?)` |
| Create basket | `INSERT INTO transactions VALUES (?, ?, ?)` + `INSERT INTO basket_items VALUES (?, ?, ?)` in one transaction |
| Update count | `UPDATE basket_items SET observed_count = ? WHERE transaction_id = ? AND item_id = (SELECT item_id FROM items WHERE item_name = ?)` |
| Replace item in one basket | `UPDATE basket_items SET item_id = ? WHERE transaction_id = ? AND item_id = ?` (the catalogue name is untouched) |
| Change member/date | `UPDATE transactions SET transaction_id = ?, member_id = ?, transaction_date = ? WHERE transaction_id = ?` (items follow by `ON UPDATE CASCADE`); conflict → refused, or merge with `UPDATE … SET observed_count = observed_count + (subquery)` |
| Delete item | `DELETE FROM basket_items WHERE transaction_id = ? AND item_id = (…)`; if none remain, `DELETE FROM transactions WHERE transaction_id = ?` |
| Delete basket | `DELETE FROM transactions WHERE transaction_id = ?` (`ON DELETE CASCADE` removes its items) |

SQL features used in the program: SELECT, INSERT, UPDATE, DELETE, WHERE, JOIN (inner, LEFT, self,
CROSS), GROUP BY, HAVING, ORDER BY, COUNT, SUM, AVG, MIN, MAX, DISTINCT, BETWEEN, LIMIT, LIKE …
ESCAPE, CASE, COALESCE, GROUP_CONCAT, scalar and `IN` subqueries, CTEs (`WITH`), `ON CONFLICT … DO UPDATE`.
`database/example_queries.sql` contains 14 named read-only queries (run on the SQL page) and 4
documented write statements.

## 7. SQL safety

* Values from users or files are **always** `?` parameters; no user value is concatenated into SQL.
  Only fixed fragments written in the code (e.g. `"t.member_id = ?"`) are joined.
* `LIKE` searches escape `%`, `_` and `\` so they match literally.
* The custom SQL box has four independent layers plus a row limit:
  1. `validate_read_only_sql` tokenises the query: text inside `'…'` strings (with `''` escapes),
     `"…"`, `` `…` `` and `[…]` identifiers and `--` / `/* */` comments is blanked **only for the
     check**. On the remaining SQL code it requires exactly one statement (one trailing `;` allowed),
     a first keyword `SELECT` or `WITH`, and no INSERT, UPDATE, DELETE, DROP, ALTER, CREATE, ATTACH,
     DETACH, PRAGMA, VACUUM, REINDEX, ANALYZE, BEGIN, COMMIT, ROLLBACK, SAVEPOINT, RELEASE, TRIGGER or
     `REPLACE INTO`. The query itself is run **unchanged**, so `SELECT 'create'`, `SELECT 'A;B'` and
     `SELECT 'A/*B*/C'` work and return their literal text (DB-39). Unterminated strings or comments
     are refused.
  2. a `mode=ro` URI connection; 3. `PRAGMA query_only = ON`;
  4. a SQLite **authorizer** on that connection that allows only SELECT, READ, FUNCTION and RECURSIVE
     actions and denies everything else (DB-42).
  The result is limited to 1,000 rows.
* Tests DB-27…29, DB-39…42 and UI-08 check these protections.
