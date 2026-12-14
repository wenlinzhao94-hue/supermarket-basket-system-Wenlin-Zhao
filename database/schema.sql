-- =====================================================================
-- Supermarket Basket Data Management and AI-Ready Analytics System
-- SQLite schema (third normal form)
--
-- members (1) ──< transactions (1) ──< basket_items >── (1) items
--
-- A "transaction" is one basket: all items bought by one member on one
-- date. basket_items stores which items are in each basket and how many
-- times that (basket, item) row was observed in the source data.
--
-- Foreign keys are only enforced when each connection runs
--     PRAGMA foreign_keys = ON;
-- DatabaseManager does this for every connection it opens.
-- =====================================================================

CREATE TABLE IF NOT EXISTS members (
    member_id        INTEGER PRIMARY KEY            -- original Member_number
                     CHECK (member_id > 0)
);

CREATE TABLE IF NOT EXISTS items (
    item_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    item_name        TEXT    NOT NULL UNIQUE
                     CHECK (length(trim(item_name)) > 0
                            AND item_name = lower(trim(item_name))
                            AND length(item_name) <= 100)
);

CREATE TABLE IF NOT EXISTS transactions (
    transaction_id   TEXT    PRIMARY KEY            -- stable basket ID, e.g. B1808-20150721
                     CHECK (length(transaction_id) > 0),
    member_id        INTEGER NOT NULL
                     REFERENCES members (member_id)
                     ON DELETE RESTRICT,
    transaction_date TEXT    NOT NULL               -- ISO format YYYY-MM-DD
                     -- date() returns NULL for impossible dates such as 2015-01-32, and a
                     -- CHECK that evaluates to NULL passes, so IS NOT NULL is required.
                     CHECK (transaction_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
                            AND date(transaction_date) IS NOT NULL
                            AND date(transaction_date) = transaction_date),
    UNIQUE (member_id, transaction_date),           -- one basket per member per day
    -- The basket ID is always rebuilt from member and date, so it cannot drift.
    CHECK (transaction_id = 'B' || member_id || '-' || replace(transaction_date, '-', ''))
);

CREATE TABLE IF NOT EXISTS basket_items (
    transaction_id   TEXT    NOT NULL
                     REFERENCES transactions (transaction_id)
                     ON UPDATE CASCADE ON DELETE CASCADE,
    item_id          INTEGER NOT NULL
                     REFERENCES items (item_id)
                     ON UPDATE CASCADE ON DELETE RESTRICT,
    observed_count   INTEGER NOT NULL
                     -- 1..1000 for every stored row, including merged rows
                     -- (same limit as MAX_OBSERVED_COUNT in src/validators.py).
                     CHECK (typeof(observed_count) = 'integer'
                            AND observed_count > 0 AND observed_count <= 1000),
    PRIMARY KEY (transaction_id, item_id)
);

-- Import history: one row per completed dataset import (audit trail).
CREATE TABLE IF NOT EXISTS import_history (
    import_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    imported_at      TEXT    NOT NULL,
    source_name      TEXT    NOT NULL,
    source_sha256    TEXT    NOT NULL,
    duplicate_mode   TEXT    NOT NULL CHECK (duplicate_mode IN ('preserve', 'remove')),
    raw_records      INTEGER NOT NULL CHECK (raw_records >= 0),
    retained_records INTEGER NOT NULL CHECK (retained_records >= 0),
    rejected_records INTEGER NOT NULL CHECK (rejected_records >= 0)
);

-- Key/value settings, e.g. the active duplicate mode and a data version
-- number that increases after every write (used to refresh cached results).
CREATE TABLE IF NOT EXISTS app_metadata (
    meta_key         TEXT PRIMARY KEY,
    meta_value       TEXT NOT NULL
);

-- ---------------------------------------------------------------------
-- Indexes
--   * members.member_id, items.item_id and transactions.transaction_id
--     are already indexed as primary keys.
--   * items.item_name is indexed by its UNIQUE constraint.
--   * UNIQUE (member_id, transaction_date) gives an index whose first
--     column is member_id, so member searches need no extra index.
--   * PRIMARY KEY (transaction_id, item_id) covers basket look-ups.
-- Only the two access paths not covered above get their own index.
-- ---------------------------------------------------------------------
CREATE INDEX IF NOT EXISTS idx_transactions_date ON transactions (transaction_date);
CREATE INDEX IF NOT EXISTS idx_basket_items_item ON basket_items (item_id);
