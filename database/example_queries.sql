-- =====================================================================
-- Example SQL queries for the supermarket basket database.
--
-- Each query starts with "-- name:" and "-- description:" lines. The
-- Streamlit page "Database and SQL Queries" reads this file and lets the
-- user run the READ-ONLY queries (SELECT / WITH) through a read-only
-- connection. The write examples at the end document the statements that
-- the BasketRepository class runs (with ? parameters); the interface never
-- runs them from this file.
-- =====================================================================

-- name: Q01 Overview totals
-- description: COUNT(*) gives basket-item rows; SUM(observed_count) gives purchase records; DISTINCT counts members, items and baskets.
SELECT COUNT(*)                          AS basket_item_rows,
       SUM(bi.observed_count)            AS purchase_records,
       COUNT(DISTINCT t.member_id)       AS unique_members,
       COUNT(DISTINCT bi.item_id)        AS unique_items,
       COUNT(DISTINCT t.transaction_id)  AS baskets,
       MIN(t.transaction_date)           AS first_date,
       MAX(t.transaction_date)           AS last_date
FROM basket_items AS bi
JOIN transactions AS t ON t.transaction_id = bi.transaction_id;

-- name: Q02 Top 10 items by purchase records
-- description: JOIN, GROUP BY, ORDER BY with a stable tie-break and LIMIT.
SELECT i.item_name,
       SUM(bi.observed_count)            AS purchase_records,
       COUNT(DISTINCT bi.transaction_id) AS baskets_containing
FROM basket_items AS bi
JOIN items AS i ON i.item_id = bi.item_id
GROUP BY i.item_id, i.item_name
ORDER BY purchase_records DESC, i.item_name ASC
LIMIT 10;

-- name: Q03 Share of baskets containing each item (subquery)
-- description: A scalar subquery supplies the total number of baskets for the percentage.
SELECT i.item_name,
       COUNT(*) AS baskets_containing,
       ROUND(100.0 * COUNT(*) / (SELECT COUNT(*) FROM transactions), 2) AS basket_percentage
FROM basket_items AS bi
JOIN items AS i ON i.item_id = bi.item_id
GROUP BY i.item_id, i.item_name
ORDER BY baskets_containing DESC, i.item_name ASC
LIMIT 20;

-- name: Q04 Most active members
-- description: Baskets (shopping days) and purchase records per member, AVG basket size.
SELECT t.member_id,
       COUNT(DISTINCT t.transaction_id) AS baskets,
       SUM(bi.observed_count)           AS purchase_records,
       ROUND(1.0 * SUM(bi.observed_count) / COUNT(DISTINCT t.transaction_id), 2) AS average_basket_size
FROM transactions AS t
JOIN basket_items AS bi ON bi.transaction_id = t.transaction_id
GROUP BY t.member_id
ORDER BY baskets DESC, purchase_records DESC, t.member_id ASC
LIMIT 10;

-- name: Q05 Monthly basket activity
-- description: Calendar-ordered monthly totals using strftime('%Y-%m').
SELECT strftime('%Y-%m', t.transaction_date) AS month,
       COUNT(DISTINCT t.transaction_id)      AS baskets,
       SUM(bi.observed_count)                AS purchase_records
FROM transactions AS t
JOIN basket_items AS bi ON bi.transaction_id = t.transaction_id
GROUP BY month
ORDER BY month;

-- name: Q06 Baskets in the first quarter of 2015 (BETWEEN)
-- description: Date-range filtering on ISO dates with BETWEEN.
SELECT t.transaction_date,
       COUNT(*) AS baskets
FROM transactions AS t
WHERE t.transaction_date BETWEEN '2015-01-01' AND '2015-03-31'
GROUP BY t.transaction_date
ORDER BY t.transaction_date;

-- name: Q07 Average, minimum and maximum basket size (CTE)
-- description: A Common Table Expression computes each basket size first; AVG/MIN/MAX summarise it.
WITH basket_sizes AS (
    SELECT transaction_id,
           SUM(observed_count) AS basket_size,
           COUNT(*)            AS distinct_items
    FROM basket_items
    GROUP BY transaction_id
)
SELECT COUNT(*)                    AS baskets,
       ROUND(AVG(basket_size), 4)  AS average_basket_size,
       MIN(basket_size)            AS min_basket_size,
       MAX(basket_size)            AS max_basket_size,
       ROUND(AVG(distinct_items), 4) AS average_distinct_items
FROM basket_sizes;

-- name: Q08 Basket size distribution
-- description: Number of baskets for each basket size (CTE + GROUP BY).
WITH basket_sizes AS (
    SELECT transaction_id, SUM(observed_count) AS basket_size
    FROM basket_items
    GROUP BY transaction_id
)
SELECT basket_size,
       COUNT(*) AS basket_count,
       ROUND(100.0 * COUNT(*) / (SELECT COUNT(*) FROM basket_sizes), 2) AS percentage
FROM basket_sizes
GROUP BY basket_size
ORDER BY basket_size;

-- name: Q09 Members buying the same item on 3 or more dates (HAVING)
-- description: HAVING filters groups after aggregation.
SELECT t.member_id,
       i.item_name,
       COUNT(DISTINCT t.transaction_date) AS purchase_dates
FROM basket_items AS bi
JOIN transactions AS t ON t.transaction_id = bi.transaction_id
JOIN items AS i        ON i.item_id = bi.item_id
GROUP BY t.member_id, i.item_id, i.item_name
HAVING COUNT(DISTINCT t.transaction_date) >= 3
ORDER BY purchase_dates DESC, t.member_id, i.item_name
LIMIT 25;

-- name: Q10 Most common item pairs (self-join)
-- description: a.item_id < b.item_id counts each unordered pair once and never pairs an item with itself.
SELECT ia.item_name AS item_a,
       ib.item_name AS item_b,
       COUNT(*)     AS baskets_together
FROM basket_items AS a
JOIN basket_items AS b ON b.transaction_id = a.transaction_id AND a.item_id < b.item_id
JOIN items AS ia ON ia.item_id = a.item_id
JOIN items AS ib ON ib.item_id = b.item_id
GROUP BY a.item_id, b.item_id, ia.item_name, ib.item_name
ORDER BY baskets_together DESC, item_a, item_b
LIMIT 10;

-- name: Q11 Items with observed_count above 1
-- description: Basket items observed more than once on the same day (preserve mode only).
SELECT bi.transaction_id, t.member_id, t.transaction_date, i.item_name, bi.observed_count
FROM basket_items AS bi
JOIN transactions AS t ON t.transaction_id = bi.transaction_id
JOIN items AS i        ON i.item_id = bi.item_id
WHERE bi.observed_count > 1
ORDER BY bi.observed_count DESC, t.transaction_date, t.member_id
LIMIT 50;

-- name: Q12 Yearly comparison
-- description: Baskets, purchase records and active members per year.
SELECT strftime('%Y', t.transaction_date) AS year,
       COUNT(DISTINCT t.transaction_id)   AS baskets,
       SUM(bi.observed_count)             AS purchase_records,
       COUNT(DISTINCT t.member_id)        AS active_members
FROM transactions AS t
JOIN basket_items AS bi ON bi.transaction_id = t.transaction_id
GROUP BY year
ORDER BY year;

-- name: Q13 Items that are in the catalogue but in no basket
-- description: LEFT JOIN with IS NULL (useful after CRUD edits).
SELECT i.item_id, i.item_name
FROM items AS i
LEFT JOIN basket_items AS bi ON bi.item_id = i.item_id
WHERE bi.item_id IS NULL
ORDER BY i.item_name;

-- name: Q14 Import history
-- description: Audit trail of dataset imports and the duplicate mode used.
SELECT import_id, imported_at, source_name, duplicate_mode,
       raw_records, retained_records, rejected_records
FROM import_history
ORDER BY import_id DESC;

-- =====================================================================
-- Write examples (documentation only; the application runs these from
-- BasketRepository with ? placeholders and values passed separately).
-- =====================================================================

-- name: W01 Create a member
-- description: CREATE - parameterised insert.
INSERT INTO members (member_id) VALUES (?);

-- name: W02 Add an item to a basket
-- description: CREATE - basket item row with a positive observed_count.
INSERT INTO basket_items (transaction_id, item_id, observed_count) VALUES (?, ?, ?);

-- name: W03 Change an observed count
-- description: UPDATE - only one basket row changes.
UPDATE basket_items
SET observed_count = ?
WHERE transaction_id = ?
  AND item_id = (SELECT item_id FROM items WHERE item_name = ?);

-- name: W04 Delete a whole basket
-- description: DELETE - ON DELETE CASCADE removes its basket_items rows.
DELETE FROM transactions WHERE transaction_id = ?;
