# Data Cleaning Strategy and Its Effect

All figures below come from `evidence/cleaning_report.csv`, `evidence/duplicate_mode_comparison.csv`
and `evidence/standardised_item_names.csv`, produced by `python tools/generate_evidence.py`.

## 1. Pipeline

| Step | Rule (implementation) | Result on the real data |
|---|---|---|
| Read | `DataLoader` reads all columns as text; UTF-8 (with/without BOM), then Windows-1252; refuses missing, empty, non-CSV, binary, malformed or header-only files and files without the three required columns. The original CSV is never written. | 38,765 rows, encoding UTF-8 |
| Missing values | A value is missing if it is null, an empty string or whitespace only. Missing values are **not** filled in; the row is rejected with a reason. | 0 missing values |
| Member number | Digits only, from 1 to 9,223,372,036,854,775,807 (the largest SQLite INTEGER). The text is converted with Python `int`, never through a float, so large numbers keep every digit; larger values are rejected instead of overflowing (`"12a"`, `"-5"`, `"3.5"`, `"0"`, `"9223372036854775808"` rejected). The same rule is used for CRUD input. | 0 invalid |
| Date | Parsed with the explicit format `%d-%m-%Y` (never guessed) and stored as ISO `YYYY-MM-DD`. Impossible dates (31-02-2015) and other formats are rejected. | 0 invalid; 2014-01-01 to 2015-12-30 |
| Item name | Trim, collapse repeated spaces, lower-case. Slashes, hyphens, dots and brackets are kept. Similar items are **not** merged (e.g. `whole milk` ≠ `uht-milk`). Names over 100 characters are rejected. | 823 records changed: `cream cheese␠` (358), `UHT-milk` (323), `roll products␠` (82), `Instant food products` (60). Distinct items 167 before and after (each raw spelling maps to exactly one item). |
| Rejection | Every rejected row keeps its CSV line number and all reasons (`; `-separated); exportable as `rejected_records.csv`. | 0 rejected |
| Duplicates | Exact duplicates = same member, ISO date and standardised item. Handled by the chosen mode (below). | 759 extra duplicate rows |
| Basket ID | `B<member>-<YYYYMMDD>` from member + date. | 14,963 baskets |
| Aggregation | One row per (basket, item) with `observed_count` = rows observed. | 38,006 basket-item rows |

## 2. Duplicate modes

| | Preserve repeated records (default) | Remove exact duplicates |
|---|---|---|
| Retained records | 38,765 | 38,006 |
| Basket-item rows | 38,006 | 38,006 |
| Baskets / members / items | 14,963 / 3,898 / 167 | 14,963 / 3,898 / 167 |
| `observed_count` | 1–4 (number of identical rows) | always 1 |
| Purchase records (`SUM`) | 38,765 | 38,006 |
| Average basket size | 2.59 records | 2.54 (= distinct items per basket) |
| Co-occurrence graph | 167 nodes, 6,260 edges | identical |

**Why two modes?** The data has no quantity and no receipt number, so a repeated
(member, date, item) row could be a data-entry duplicate *or* a genuine second unit. Preserve mode
keeps the information without claiming it is a quantity; remove mode is the conservative choice
if the repeats are believed to be errors.

**What changes and what does not.** Item frequencies, member purchase-record counts and basket
sizes depend on the mode. Baskets, basket-item pairs and therefore co-occurrence weights,
support, confidence and lift do **not**, because co-occurrence uses the *set* of items in a basket.

**Switching mode** requires *Load and clean data* with the other mode, then *Import into database*
after confirming. Import replaces (never adds to) the stored data in one transaction, after
backing up the current database, so switching back and forth never accumulates records.

## 3. Basket assumption and its limits

All items bought by one member on one date form one basket. Consequences:

* Different members are never merged (the member is part of the ID); different dates of the same
  member are never merged (the date is part of the ID). `UNIQUE(member_id, transaction_date)`
  and a CHECK that the ID equals `'B' || member_id || '-' || date` enforce this in the database.
* A member who shopped twice on one day appears as one basket. The data cannot separate these
  trips, so a basket is an **analysis unit**, not a verified receipt.
* 67.4% of baskets have exactly 2 records and the largest has 11, so baskets are small; this keeps
  co-occurrence counts and lift values modest (see `ALGORITHM.md`).

## 4. Analytical boundaries

No price, revenue, profit, confirmed quantity, store, city, gender, payment method, customer type,
rating, time of day or receipt ID exists, so the system produces no statistics, charts or
conclusions about them. Purchase-record counts are never called sales, `observed_count` is never
called a confirmed quantity, and co-occurrence is never described as causation.
