# Testing and Debugging

## 1. How to run

```bash
python -m unittest discover -s tests -v      # verbose run of every test
python tools/run_test_report.py              # run + write evidence/test_results.md and .csv
python -m unittest tests.test_algorithm -v   # one group only
```

Every test creates its own temporary folder (configuration, database, logs, exports, charts) and
deletes it afterwards. The real `database/supermarket.db`, `logs/activity.log` and the original CSV
are never modified (LOAD-12 checks the CSV bytes are unchanged).

## 2. Test groups

| File | IDs | What is tested |
|---|---|---|
| `test_data_loader.py` | LOAD-01 … 12 | valid CSV, missing file, missing columns, empty file, header only, wrong extension, binary content, malformed CSV, BOM / Windows-1252, extra columns, uploads, original file unchanged |
| `test_data_cleaner.py` | CLEAN-01 … 14, VAL-01 … 02 | DD-MM-YYYY conversion, ambiguous dates, invalid dates, null/empty/whitespace values, invalid member numbers, multiple reasons, name standardisation, no merging of similar items, preserve mode, remove mode, basket IDs, different dates/members, same-day grouping, observed_count and member validation |
| `test_database.py` | DB-01 … 30 | tables and indexes, FK enforcement, PK/FK/UNIQUE/NOT NULL/CHECK, ID consistency, import counts, idempotent re-import with backup, rollback of a failed import, mode switch, persistence after reconnect, full CRUD with conflicts and merges, cascades, no empty baskets/orphans, data_version, transaction rollback, combined filters, invalid filters, empty results, SQL-injection strings, read-only SQL guard and connection, all predefined queries |
| `test_analytics.py` | ANA-01 … 13 | totals, basket-size statistics and distribution, item frequency with tie order, least frequent, member activity, repeat purchases, monthly/daily/yearly trends, item trend, filtered statistics, SQL pairs, largest baskets, statistics after CRUD |
| `test_algorithm.py` | ALG-01 … 16 | the specification example (weights 2 and 1, no double counting, no self-loop, Top-1 bread, support/confidence 2/3, lift 1), directional confidence, isolated node, unknown item, empty baskets, Top-K > neighbours, lift/minimum options, invalid parameters, subgraphs, SQL cross-check, observed_count not inflating edges, filter + CRUD, benchmark |
| `test_exporter.py` | EXP-01 … 07 | CSV columns/rows, cleaned/rejected/report exports, report bundle and ZIP, safe file names, binary matrix (0/1 only, shape, index), filtered/empty matrix, recommendation export |
| `test_visualisation.py` | VIS-01 … 05 | six PNG charts, titles and axis labels, empty data, 300-DPI output, small-network regression |
| `test_integration.py` | INT-01 … 03, REAL-01 … 08 | full pipeline, consistency after CRUD, log content; real-dataset figures in both modes; system = independent baseline in both modes; binary matrix correctness and CSV round trip; filtered export = filter |
| `test_config.py` | CFG-01 … 03 | shipped config, folder creation, invalid settings |
| `test_user_interface.py` | UI-01 … 08 | Streamlit `AppTest`: all 8 pages render, dashboard metrics, re-runs do not re-import, filter + reset, invalid filter message, CRUD form, delete confirmation, read-only SQL page |
| `test_initialisation.py` | INIT-01 … 08 | first-run import once, delete-all + restart stays empty, empty-database statistics, manual re-import, failed import rolled back (bad file, limit exceeded), missing CSV, databases from the earlier version |
| `test_limits_and_sql_guard.py` | VAL-03, VAL-04, CLEAN-15, DB-31 … 42 | member-number boundaries (1, 2^63−1, 2^63, very long, float-looking), exact large IDs in cleaner/CRUD/import; observed_count limit for input, merges (normal, exactly 1000, over 1000 + rollback), schema CHECK and import; SQL strings containing keywords/`;`/comments, legal SELECT/WITH, rejected writes and multiple statements, each connection safety layer |
| `test_recommendation_network.py` | ALG-17 … 22 | network = table for 3 rankings × 4 minimums × 4 Top-K × 3 items (real data); lift network differs from the old star; lift(whole milk, other vegetables) < 1 from counts; empty graph, isolated node, missing pair, rows not in graph |
| `test_ui_state.py` | STATE-01, UI-09 … 14 | `StoredResult` matching; recommendation stamped with its parameters; empty recommendation shows a message instead of a chart; filter change, CRUD and re-import discard stale recommendation / matrix / chart list on Export; empty database after delete-all + restart on all pages |
| `test_evidence.py` | EVD-01 … 07 | evidence from the CSV in both modes passes the independent baseline and leaves the user database unchanged; `--rebuild` removed; repeated runs identical; CRUD-modified snapshot; empty snapshot; independent baseline by hand |
| `test_evidence_outputs.py` (final round) | EVD-08 … 16 | manifest equals the files on disk (path + SHA-256); repeated run in the same folder; normal run then empty database (stale cleaning files, charts 06/08 and trend table removed, `not_generated` explains why); normal run then CRUD snapshot; user files never deleted (notes, timestamped exports, screenshots, a user file at a generated path renamed `.preserved-…`, an edited generated file kept); failure before the commit leaves the folder byte-identical; failure during the commit leaves status `incomplete` and the next run recovers; missing item pair and an item without neighbours; tampered manifest cannot delete files outside the output folders |
| `test_environment_info.py` (final round) | ENV-01 … 06 | package versions from metadata; `PackageNotFoundError` → `Not installed`; other errors → `Unavailable (<reason>)`; missing core package detected with an install message; a real Python without any requirements stops with that message (no traceback); evidence completes when Streamlit is reported as not installed |
| `test_schema_upgrade.py` (final round) | MIG-01 … 05 | an old-schema `basket_items` (no `<= 1000`) is upgraded at start-up with rows, user edits, `data_version` and import history unchanged, a backup written and the CHECK enforced afterwards; second start is a no-op; a stored count above 1000 → not upgraded, warning, data unchanged; failure inside the transaction → rolled back, app still starts; a new database needs no upgrade |
| `test_ui_state.py` (final round addition) | UI-15 | charts saved from the Export page have timestamped names and never use the fixed evidence names |

Small test datasets with hand-calculated answers are used for logic tests; the real dataset is
used to verify the baseline figures (REAL-xx, EVD-xx), never as a replacement for the application's
data source. Baseline values are not only typed into tests: REAL-06 and EVD-01/02 compare the system
with `tools/independent_baseline.py`, a plain-Python recalculation from the CSV that does not use `src`.

**Changed existing test.** DB-29 expected `sqlite3.OperationalError` from a write on the read-only
connection. With the new SQLite authorizer the write is stopped earlier with
`sqlite3.DatabaseError: not authorized` (the parent class of `OperationalError`). The test now expects
`sqlite3.DatabaseError` and additionally checks that the data is unchanged; the `mode=ro`/`query_only`
layers are still tested separately in DB-42. No other existing test was changed, removed or weakened.

**Final round.** No existing test was removed or weakened. `tests/test_user_interface.py` and
`tests/test_ui_state.py` now raise `unittest.SkipTest` at import when Streamlit is not installed, so in
such an environment their 16 tests are reported as *skipped / not run* instead of an import error; with
Streamlit installed (the normal case) they run exactly as before.

## 3. Latest results

Full table (generated from the actual run, one row per test with ID, description, expected
result, actual result and status): **`evidence/test_results.md`** / `evidence/test_results.csv`.

Final round, run on 2026-12-12 with Python 3.11.18 on Linux (the development container), in a new
virtual environment created only with `python -m pip install -r requirements.txt` (`pip check`: no broken
requirements): **185 tests (164 earlier + 21 new), 185 Pass, 0 Fail, 0 Error, 0 skipped**, about 70 s,
both with `python -m unittest discover -s tests -v` and with `python tools/run_test_report.py`.

Additional run in a second virtual environment **without Streamlit** (only pandas, numpy, matplotlib,
networkx): 169 tests passed, the 2 interface modules (16 tests) were reported as skipped, and
`tools/generate_evidence.py` completed with `"streamlit": "Not installed"` in the metadata.

`python -m streamlit run app.py` was started in the clean environment (health endpoint `ok`); all eight
pages were opened in Chromium with Playwright with 0 exceptions shown. Results on Windows or macOS have
**not** been observed.

## 4. Problems found during development and how they were fixed

These are the real problems found by running the code and tests during the first development round.
The problems fixed in the review round (P1–P7) are recorded in `DEVELOPMENT_NOTES.md` §4 and, with
results taken from the actual run, at the end of `evidence/test_results.md`.

| # | Found by | Problem | Cause | Fix |
|---|---|---|---|---|
| 1 | Headless run of every page (AppTest) | `TypeError: item_monthly_trend() got multiple values for argument 'item_name'` on Basket Analytics | The UI's cache helper passed the filter positionally, but `item_monthly_trend` had `item_name` as its first parameter | The helper now passes `basket_filter=` by keyword for every analytics method |
| 2 | Headless run with a temporary config | `ValueError: … is not in the subpath …` on Data Management | `Path.relative_to(project_root)` fails when a path is outside the project | Added `AppConfig.display_path()` which falls back to the full path |
| 3 | DB-03 | The database accepted the impossible date `2015-01-32` | `date('2015-01-32')` returns NULL in SQLite, and a CHECK whose result is NULL **passes** | Added `date(transaction_date) IS NOT NULL` to the CHECK |
| 4 | UI-01 | `FT_Render_Glyph … raster overflow` on the Recommendations page | A 2-node network drawn on one horizontal line has a zero y-range, so the rotated edge-label transform explodes | Explicit, non-zero axis limits in `network_chart`; regression test VIS-05 |
| 5 | Visual check of the saved chart | Ego network showed all 55 neighbour-to-neighbour edges, so weights were unreadable | Subgraph included edges between neighbours | `ego_subgraph` now returns a star of the K ranked edges with weight labels (option to include neighbour edges) |
| 6 | Reading the evidence file | Repeat-purchase summary exported as `3898.0` | Mixed int/float values were coerced to float in a DataFrame | `overview_frame` keeps `dtype=object` |
| 7 | Checking Streamlit 1.68 signatures | `use_container_width` is deprecated | API change in Streamlit | Removed; default `width="stretch"` is used |
| 8 | ANA-06, ANA-12, ALG-10 failed on first run | My hand-calculated expectations were wrong (9 member-item pairs, not 8; equal-size baskets are ordered by distinct items; milk is in every basket so all its lifts tie at 1) | Test-writing mistakes, not code faults; re-checked by hand | Corrected the expected values and docstrings |

## 5. Manual Streamlit test checklist

Automated coverage exists for some rows (column *Automated*); the browser-only rows were **not run
by me by hand**. Screenshots in `evidence/screenshots/` were captured from the running app with
Playwright (page navigation, *Load and clean data*, running a predefined query, viewing a basket,
a lift recommendation with minimum 20, and an empty database after delete-all + restart).
Please fill in the *Result* column when you test on your computer (`python -m streamlit run app.py`).

| ID | Steps | Expected | Automated | Result |
|---|---|---|---|---|
| M-01 | Start the app for the first time (no `supermarket.db`) | Database created, default CSV imported, sidebar caption "First run: imported…" | UI-01 | Not Run |
| M-02 | Restart the app | Caption "Existing database loaded."; CRUD changes still present | DB-10, UI-03, INIT-01 | Not Run |
| M-03 | Click each of the 8 pages in the sidebar | Every page loads without an error | UI-01 (screenshots) | Not Run |
| M-04 | Data Management → Default CSV → Load and clean data | Metrics 38,765 / 38,765 / 0 / 759; tabs show raw, cleaned, rejected, report | screenshot 02 | Not Run |
| M-05 | Upload a CSV without `itemDescription` | Red message listing the missing column; no crash | LOAD-03 | Not Run |
| M-06 | Upload a `.txt` file renamed to `.csv` containing binary data | Clear error message | LOAD-07 | Not Run |
| M-07 | Choose *Remove exact duplicates*, load, tick confirmation, Import | Backup created; Dashboard shows 38,006 records, 14,963 baskets | DB-09, REAL-04 | Not Run |
| M-08 | Import the same file and mode again | Info "already imported"; statistics unchanged | DB-07 | Not Run |
| M-09 | Import button without ticking confirmation (populated DB) | Button disabled | – | Not Run |
| M-10 | Download cleaned data, rejected records and cleaning report | Three CSV files download | EXP-02 | Not Run |
| M-11 | Sidebar filters: member 3737 → Apply | Scope banner shows member 3737; numbers change on all analysis pages | UI-04 | Not Run |
| M-12 | Filters: start date after end date | Error "start date must be on or before"; old scope kept | DB-25 | Not Run |
| M-13 | Filters: item "whole milk" + year 2015 + min size 3 | Banner lists all three conditions; record table shows whole baskets | DB-23 | Not Run |
| M-14 | Reset filters | All widgets back to defaults; full scope | UI-04 | Not Run |
| M-15 | Database page: search basket ID `B1808-20150721` | Basket rows shown | – | Not Run |
| M-16 | Database page: item-name search `milk'; DROP TABLE items;--` | Empty result, no error, tables intact | DB-27 | Not Run |
| M-17 | Predefined SQL: choose each query → Run | SQL shown and results displayed | DB-30 (screenshot 03) | Not Run |
| M-18 | Custom SQL: `DELETE FROM members` | Error; nothing deleted | UI-08 | Not Run |
| M-19 | CRUD Add: create member 99999; create basket for 99999 on 2015-12-31 with "whole milk" | Success messages; basket `B99999-20151231` | UI-06, DB-12 | Not Run |
| M-20 | CRUD Add: add "soda" with count `0`, then `1.5`, then `abc` | Three clear validation errors | DB-13, VAL-01 | Not Run |
| M-21 | CRUD Update: change count; replace item; replace with an item already present (without/with merge) | Correct results; conflict message without merge | DB-14 … 16 | Not Run |
| M-22 | CRUD Update: move a basket to a member/date that already has a basket | Conflict message; with "merge" ticked, baskets combined | DB-18 | Not Run |
| M-23 | CRUD Delete: delete the only item of a basket | Warning shown first; basket removed after confirmation | DB-19 | Not Run |
| M-24 | CRUD Delete: Delete basket without ticking confirmation | Button disabled | UI-07 | Not Run |
| M-25 | After M-19 … M-23, open Dashboard, Analytics, Recommendations | Numbers, charts and recommendations reflect the edits | INT-02, ANA-13 | Not Run |
| M-26 | Recommendations: select "whole milk", Top-K 5, rank by lift, minimum 20 | Five rows, lift descending, all counts ≥ 20 | ALG-10 | Not Run |
| M-27 | Recommendations: run timing benchmark | Table with 4 rows | ALG-16 | Not Run |
| M-28 | Export: each export button; download ZIP; generate charts; build and save matrix | Files appear in `exports/` and `charts/`; downloads work | EXP-xx, VIS-01 | Not Run |
| M-29 | Filter to member 1 (no such member) then open each analysis page | "No baskets match" warnings, no crash | VIS-03, DB-26 | Not Run |
| M-30 | System Information | Integrity "ok", FK enforced, current mode, recent log lines | – | Not Run |
| M-31 | Delete every basket of a small test database, restart the app | Warning "all baskets have been deleted"; nothing re-imported | INIT-02, UI-14 (screenshot 10) | Not Run |
| M-32 | Recommendations: rank by lift, minimum 20 | Network shows exactly the table's items; note states ranking/Top-K/minimum | ALG-17, screenshot 09 | Not Run |
| M-33 | Run a recommendation, change a filter, open Export | Message that the previous recommendation was discarded; nothing exported | UI-11 | Not Run |
| M-34 | Custom SQL: `SELECT 'A;B', 'create', 'A/*B*/C'` | Three columns with the literal texts | DB-39 | Not Run |
| M-35 | CRUD: merge two rows whose counts add up to more than 1000 | Error message; both rows unchanged | DB-34, DB-35 | Not Run |
