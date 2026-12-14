# Development Notes: Requirements, Change Record, Limitations and AI Assistance

> The coursework brief and marking rubric (.docx) were **not available** during development; only the
> CSV file was uploaded. The classification below follows the task description supplied by the student,
> which quotes the brief's seven Required System Features and the list of extension features. Please
> check it against the official brief.

## 1. Requirement classification

### 1.1 Mandatory requirements (the seven Required System Features)

| # | Feature | Where |
|---|---|---|
| 1 | Software design and object-oriented programming | `src/` classes, `docs/ARCHITECTURE.md` |
| 2 | Data loading, cleaning and preparation | `DataLoader`, `DataCleaner`, `docs/DATA_CLEANING.md` |
| 3 | SQL database design and CRUD operations | `database/schema.sql`, `DatabaseManager`, `BasketRepository`, `docs/DATABASE.md` |
| 4 | Basket analytics and AI-ready insights | `BasketAnalytics`, binary matrix |
| 5 | Data structures and algorithms (Option A: co-occurrence graph) | `AlgorithmService`, `docs/ALGORITHM.md` |
| 6 | Presentation, visualisation and output | `UserInterface`, `VisualisationService` |
| 7 | Extension features (choose and implement extensions) | see 1.2 |

The full mapping to files, methods and tests is in `docs/TRACEABILITY.md`.

### 1.2 Optional extensions implemented

| Extension | Status |
|---|---|
| Filtered data export | implemented, tested (EXP-01, REAL-08) |
| Analytical report export | implemented, tested (EXP-03, EXP-07) |
| Activity logging | implemented, tested (INT-01, INT-03) |
| Invalid input handling | implemented, tested (LOAD, CLEAN, VAL, DB, UI tests) |
| Editable basket records (CRUD) | implemented, tested (DB-11…20, DB-31…38) |
| Configuration file (`config.json`) | implemented, tested (CFG-01…03) |
| **Unit testing (`unittest`)** | an **optional extension**, not a mandatory requirement; implemented with 185 tests (164 up to round 2, 21 added in the final round) |
| README | implemented |

### 1.3 Additional design decisions (not required by the brief, chosen during development)

| Decision | Reason |
|---|---|
| Two duplicate modes (preserve with `observed_count`, remove) | The data cannot show whether repeated rows are errors or real repeats. |
| Global `observed_count` limit 1..1000 (also for merges and imports) | Protects against typing errors and unbounded merges; one rule in Python and in the schema. |
| Member numbers 1..9,223,372,036,854,775,807 | The range SQLite can store exactly; larger numbers are rejected instead of overflowing. |
| Persistent initialisation state | The first-run import must happen once; a database emptied by the user must stay empty. |
| `StoredResult` for session results | Results must never be shown or exported for a different data state. |
| Recommendation network = recommendation table | The chart must show the same items as the table it illustrates. |
| Evidence from a temporary database + independent baseline | Evidence must be reproducible and must not depend on or change the user's database. |
| Four-layer read-only SQL page | Allow any harmless SELECT while blocking writes. |

## 2. Known limitations of the system

| Area | Limitation |
|---|---|
| Data | Only member, date and item are available; no quantities, prices, receipts or times. Baskets are member-day units, not verified receipts. |
| Duplicates | Whether repeated rows are errors or real purchases cannot be decided from the data; the system offers two modes instead of guessing. |
| Algorithm | Only item **pairs** are analysed. Rules with larger itemsets would need Apriori/FP-Growth. Lift is unstable for rare items, hence the minimum co-occurrence. |
| Recommendations | Based only on co-occurrence; no personalisation, no time decay, no evaluation on held-out baskets. |
| Concurrency | SQLite allows one writer at a time; designed for a single local user. |
| Item catalogue | Items can be added but not renamed or deleted from the UI; members can be created but not deleted. |
| Custom SQL page | Table-valued PRAGMA functions (e.g. `pragma_table_info`) are refused by the authorizer even though they only read. |
| Old databases | Since the final round an old database is upgraded at start-up (backup, one transaction, no re-import; README §6.1). An old database with a stored `observed_count` above 1000 is **not** upgraded and keeps its old CHECK; the Python checks still enforce the limit for new writes. Only this one schema change is handled. |
| Saved charts | When filters or data change, the download list of saved charts is cleared, but PNG files already written to `charts/` stay there (their names carry a timestamp). |
| Evidence folders | Files written by evidence runs **before** the manifest existed are unknown to the script: they are kept, or renamed `.preserved-<time>` when a new file needs the name. |
| Platform | All automated tests and screenshots were run on Linux with Python 3.11.18. Windows and macOS were **not** tested. |
| Manual testing | The manual checklist in `TESTING.md` has not been completed by a person. |

## 3. Possible future improvements and alternatives

1. Association-rule mining for larger itemsets (FP-Growth) on the AI-ready matrix.
2. Incremental graph updates after CRUD instead of a rebuild.
3. Evaluation of recommendations (hit rate on a time-based split).
4. An audit table of CRUD changes; PostgreSQL for multi-user access.

| Choice made | Alternative | Why the choice was made |
|---|---|---|
| SQLite | PostgreSQL / MySQL | No server needed; full relational features for the coursework. |
| Streamlit | Tkinter, Flask, Dash | Fast data-heavy UI in pure Python. |
| Matplotlib | Plotly, Altair | Static 300-DPI PNG output with precise control. |
| NetworkX graph | plain dict of dicts | Tested container and layouts; the algorithm is written explicitly either way. |
| Replace-style import | append / upsert | Re-importing must never double-count. |
| Explicit SQL | ORM | The coursework assesses SQL. |
| unittest | pytest | Standard library, no extra dependency (optional extension, see 1.2). |

## 4. Technical change record – review and fix round (2026-12-12)

The original version is kept as git commit `2666e4e`; the changes below are in the next commit(s)
on the same branch, so every change can be compared with `git diff`. "Before" behaviour was
reproduced by running the original commit; "after" results come from the actual test run
(`evidence/test_results.md`, section "Problems fixed in the review round").

| # | Original problem (observed before the fix) | Cause | Change | Reason | Tests | Actual result | Remaining limitation |
|---|---|---|---|---|---|---|---|
| P1 | After deleting every basket and restarting, the original CSV was imported again (reproduced: 5 baskets back after restart). | `initialise()` treated "no basket rows" as "first run". | `app_metadata.initialised` flag written inside every import/CRUD transaction; `import_history` also counts; `startup_state` distinguishes first run, user-emptied, failed import, missing CSV; a failed first import is caught, rolled back and reported in English; empty-database pages say why they are empty. | User deletions must be respected; first-run import must still happen exactly once. | INIT-01…08, UI-14; screenshot 10 | All pass (164/164 in the round-2 run) | Deleting the database file starts a fresh first-run import (intended). |
| P2 | The Export page kept showing and exporting the last recommendation, matrix and chart list after filters, data or CRUD changed. | Plain `st.session_state` values without the state they came from. | `StoredResult` (data + data_version + filter key + parameters + time); `_current()` discards mismatches with a message; the report includes a recommendation only if it matches, together with its settings. | Old results must never look current. | STATE-01, UI-09, UI-11…13 | All pass | PNG files already saved stay on disk. |
| P3 | With ranking by lift/confidence or a minimum co-occurrence, the network showed other items than the table. | The chart used `ego_subgraph` (K strongest co-occurrence neighbours). | `recommendation_subgraph()` built from the table rows; title/legend/note/caption say edges are co-occurrence counts and state metric, Top-K and minimum; empty table → message, no chart; global network labelled separately; same in exported chart 06 and evidence. | The chart must illustrate the table. | ALG-17, ALG-18, ALG-20…22, UI-10; screenshot 09 | All pass | Edge labels only up to 30 edges (the slider maximum). |
| P4 | `generate_evidence.py` used the user database; `--rebuild` re-imported into it; item names and benchmark values were typed into the script; edges were read with `graph[a][b]` (KeyError if missing). | Script reused the application configuration. | Temporary evidence database from the CSV with explicit `--mode`, or from a read-only copy (`--database`); `--rebuild` removed; `evidence_metadata.json`; items chosen from the data; `pair_metrics` for safe access; comparison with `tools/independent_baseline.py` (plain Python, no `src`). | Evidence must be reproducible, independent and harmless. | EVD-01…07, REAL-06 | All pass; user DB hash unchanged by a run | Timing values differ between runs. |
| P5 | Member numbers above 2^63−1 were accepted by the cleaner and silently stored as −9223372036854775808; CRUD raised an unhandled `OverflowError`. | `pd.to_numeric(...).astype("int64")` overflow; no upper bound. | `member_number_from_text`: digits only, exact `int`, range 1…9223372036854775807, used by cleaner and CRUD; clear rejection reason. | Wrong IDs must never be stored. | VAL-03, VAL-04, CLEAN-15, DB-31, DB-32 | All pass | Leading zeros still accepted (`0012` → 12) as before. |
| P6 | Merging two rows could store observed_count 1200 (reproduced), above the documented limit of 1000. | Merges added counts without a check; schema had no upper bound. | **Global** limit: checked before `replace_basket_item` and `move_basket` merges and before import; `ValidationError` inside the transaction → rollback; schema `CHECK (observed_count <= 1000)`. | One consistent rule for UI, Python, DB and docs; no silent truncation. | DB-33…38, INIT-06 | All pass | Old database files kept their old CHECK (handled in the final round, F3). |
| P7 | `SELECT 'create'` and `SELECT 'A;B'` were refused; `SELECT 'A/*B*/C'` was silently changed to `SELECT 'A C'` (reproduced). | Regex check removed comments and looked for keywords/semicolons inside strings. | Tokenising validator that ignores literals, quoted identifiers and comments and returns the query unchanged; SQLite authorizer added to `mode=ro` + `query_only`. | Harmless queries must run exactly as written; writes must still be impossible. | DB-28, DB-29 (expectation widened to `sqlite3.DatabaseError`, see TESTING.md), DB-39…42, UI-08 | All pass | Table-valued PRAGMA functions refused. |
| D1 | Documentation: "Published Dataset Figures", unittest described as "required by the brief", unverified OS claims. | Wording in the first version. | "Independently Calculated Dataset Baseline"; requirement classification (section 1); README rewritten with the requested sections; "verified on Linux only". | Accuracy. | – | – | Brief and rubric still not available for comparison. |

Statistics logic that was already verified (cleaning, aggregation, analytics SQL, graph construction,
metrics) was **not changed**; the baseline below was re-checked after all changes and is identical.

| Baseline (preserve mode, original CSV) | Independent recalculation | System |
|---|---|---|
| Records / members / items / baskets | 38,765 / 3,898 / 167 / 14,963 | same |
| Duplicate extra rows / aggregated rows / standardised names | 759 / 38,006 / 823 | same |
| Mean / min / max basket size, date range | 2.5907 / 2 / 11, 2014-01-01 … 2015-12-30 | same |
| Graph nodes / edges; top pairs | 167 / 6,260; 222, 209, 174, 167, 158 | same |
| Remove mode records / baskets; matrix | 38,006 / 14,963; 14963 × 167 | same |

Source: `evidence/baseline_verification.csv` (33 checks in round 2, all MATCH; 36 since the final
round, all MATCH) and REAL-06.

## 4.1 Technical change record – final round (2026-12-12)

"Before" behaviour was observed on the round-2 version (commit `941ca5e`); "after" results come from the
actual runs listed in the last column. The statistics and algorithm logic, the Streamlit layout and the
original CSV were not changed (CSV SHA-256 `009a65ac…9c54fd` before and after).

| # | Original problem | Root cause | Change | Reason | Tests | Actual result | Remaining limitation |
|---|---|---|---|---|---|---|---|
| F1 | Running `generate_evidence.py` twice into the same folders mixed two runs: after a normal run and then an empty-database run, the old cleaning report, cleaned data, chart 06, chart 08 and the trend table were still there, next to metadata that described the empty database. A failure in the middle could also leave half-written outputs. | The script wrote straight into the output folders and had no record of which files belonged to which run. | `tools/generate_evidence.py`: all outputs are written to a staging folder; `commit_outputs` moves them into place only after the run succeeded. `evidence_metadata.json` lists every generated file with SHA-256 (`generated_files`). Files from the previous manifest that were not generated again are deleted only if still unchanged (`removed_stale_files`); edited ones are kept (`kept_modified_files`); a foreign file at a needed path is renamed `.preserved-<time>` (`preserved_user_files`); outputs that could not be produced are listed with a reason (`not_generated`, also in `analysis_results.md`); during the commit the metadata says `incomplete`, the complete metadata is written last. New consistency checks: matrix only 0/1, no identifier column in the matrix, source CSV unchanged by the run. UI-saved charts now get timestamped names (`src/user_interface.py`, `_save_all_charts`) so they cannot overwrite evidence charts (the Export page already promised timestamped names). | Evidence must describe exactly the files that are present; user files must never be lost. | EVD-08…16, UI-15 | All pass. Project evidence regenerated: 36/36 checks MATCH, 35 files in the manifest; a second run gave no removed/preserved files; `database/supermarket.db` hash unchanged (`751358bc…`). | Files from pre-manifest runs are not recognised (see section 2). One-time step done for this project: the 36 old generated files that were tracked in git and unchanged since the last commit were removed before the first manifest run; the new run rewrote them (charts and most tables byte-identical). |
| F2 | Evidence generation stopped with `PackageNotFoundError` when Streamlit (not used by the script) was missing; a missing core package gave an ImportError traceback. | `importlib.metadata.version()` called for every package without error handling. | New `tools/environment_info.py`: `Not installed` / `Unavailable (<reason>)`, never an invented version; core packages checked with `importlib.util.find_spec` before pandas is imported, with the message "Missing required Python package(s): … run: python -m pip install -r requirements.txt". UI tests skip with a reason when Streamlit is missing. `tools/run_test_report.py` now records OS, Python, package versions, the command and passed/failed/errored/skipped counts. | Optional packages must not block evidence; missing core packages must be reported clearly. | ENV-01…06 | All pass. Manual run in a venv without Streamlit: evidence completed, `"streamlit": "Not installed"`; 169 tests pass, 16 UI tests reported as skipped. | Checked on Linux only. |
| F3 | A database created before the round-2 `observed_count <= 1000` CHECK kept the old table definition. | `CREATE TABLE IF NOT EXISTS` does not alter an existing table. | `DatabaseManager.observed_count_limit_state()` and `migrate_observed_count_limit()`; called by `SystemServices.initialise()` (result in `schema_status`, shown in the sidebar caption, logged). Backup first; one `BEGIN IMMEDIATE` transaction copies the rows into a table built from `schema.sql`, replaces the old table, recreates the index and verifies row count, sum and foreign keys; any failure rolls back. Not upgraded if a stored count is above 1000. | Users must not have to delete their database (and their CRUD edits) to get the new rule. | MIG-01…05 | All pass. Also run on a copy of the real pre-fix database (`0c56555c…`): `legacy` → `migrated`, 38,006 rows / sum 38,765 / 14,963 baskets / metadata unchanged, integrity `ok`, 0 FK violations; second call `not_needed`. | Only this one schema change is detected and upgraded. |
| F4 | Documentation | – | README §6.1 (database compatibility), §10 (185 tests, skipped UI tests), §11 (manifest behaviour, package versions), §12; TESTING, TRACEABILITY, this file. | Accuracy. | – | – | The coursework brief and rubric are still not available in the project files, so `TRACEABILITY.md` maps the requirements as given in the student's instructions. |

No existing test was deleted or weakened in this round; 21 tests were added (164 → 185).

## 5. Record of AI-assisted development (for disclosure)

The first version, the review round and the final round were all produced with an AI assistant (Claude Code), from
the student's task descriptions and the uploaded CSV file:

| Item | AI contribution |
|---|---|
| Project structure, all `src/` modules, `app.py`, `config.json`, `requirements.txt` | Written by the AI; modified by the AI in the review round. |
| `database/schema.sql`, `database/example_queries.sql` | Written by the AI. |
| All tests in `tests/` and the scripts in `tools/` | Written by the AI (46 tests and `independent_baseline.py` added in the review round; 21 tests and `environment_info.py` added in the final round). |
| `README.md` and everything in `docs/` | Written by the AI. |
| `evidence/`, `charts/`, `exports/`, `database/supermarket.db`, `logs/activity.log` | **Generated by running the code** in the AI's Linux container (Python 3.11.18); not typed by hand. Screenshots were captured from the running Streamlit app with Playwright. |
| Problems in `TESTING.md` §4 and section 4 above | Found by running tests and the app, or listed in the student's review instructions; fixed by the AI. |

Not done by the AI: the Reflective Report, any personal reflection or statement of the student's own
contribution, testing on Windows/macOS and the manual checklist. Suggested before submission: read every
module so that you can explain it, re-run the tests and `tools/generate_evidence.py` on your computer,
complete the manual checklist, compare `TRACEABILITY.md` with the official brief and rubric, and follow
your university's rules on declaring AI assistance.
