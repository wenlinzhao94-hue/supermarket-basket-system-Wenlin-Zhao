# Supermarket Basket Data Management and AI-Ready Analytics System

## 1. Overview

A Python application for supermarket managers to **clean, store, search, edit, analyse and
visualise shopping-basket data**, and to prepare it for future AI work (association rules,
market basket analysis, recommender systems).

* **Data**: `data/Supermarket_dataset_PAI.csv` (38,765 records: `Member_number`, `Date`, `itemDescription`)
* **Stack**: Python 3.11 · pandas · SQLite (`sqlite3`) · Streamlit · Matplotlib · NetworkX ·
  `itertools` · `collections` · `logging` · `unittest` · `pathlib` · JSON configuration
* **Algorithm (Option A)**: weighted, undirected **item co-occurrence graph** with related-item
  recommendations (support, confidence, lift)
* No API keys, paid services or cloud servers are needed.

## 2. System requirements

| Item | Requirement / status |
|---|---|
| Python | **3.11** (all checks were run with Python 3.11.18). Other versions were not tested. |
| Operating system | Verified **only on Linux** (the development container). The code uses `pathlib` and no OS-specific calls, but Windows and macOS were **not** tested; please run the test suite there before relying on it. |
| Browser | Any current browser for the Streamlit interface (screenshots were taken with Chromium). |
| Disk | About 20 MB for the project, database and generated files. |

## 3. Dependencies and installation

Third-party packages (exact versions in `requirements.txt`, the versions that were tested):
pandas 3.1.2, numpy 2.4.6, matplotlib 3.11.2, networkx 3.6.1, streamlit 1.68.0.
Everything else (`sqlite3`, `logging`, `unittest`, `pathlib`, `json`, `itertools`, `collections`,
`csv`) is part of the Python standard library.

Commands verified on Linux (bash):

```bash
cd supermarket_basket_system
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

On Windows the equivalent commands are `py -3.11 -m venv .venv` and `.\.venv\Scripts\Activate.ps1`
(not verified by the developer; if PowerShell blocks the activation script run
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once). In PyCharm or VS Code, open the project
folder, select the `.venv` interpreter and run the same commands in the built-in terminal.

## 4. Starting the application

```bash
python -m streamlit run app.py
```

Streamlit prints a local address (normally http://localhost:8501). If the port is busy use
`python -m streamlit run app.py --server.port 8502`. Run every command from the project folder
(the folder that contains `app.py`).

## 5. Dataset location

The original coursework file is `data/Supermarket_dataset_PAI.csv`. It is only read, never written.
The path is set in `config.json` (`paths.default_csv`). Files uploaded in the app are copied, with a
timestamp, to `data/uploads/`.

## 6. Database initialisation

The SQLite database is `database/supermarket.db`; its schema is `database/schema.sql`.

| Situation at start-up | What happens |
|---|---|
| New database (never initialised) | The default CSV is cleaned and imported **once**, in one transaction (preserve mode). |
| Database with data | Opened unchanged; CRUD changes are kept. |
| Database initialised before but now empty (the user deleted every basket) | **Not** re-imported. Pages show an English message explaining that the data was deleted and how to import again. |
| First import fails (unreadable or invalid CSV, limit exceeded) | The transaction is rolled back, the database stays uninitialised and an English message is shown; the next start or a manual import can try again. |
| Default CSV missing | The database stays empty; upload a CSV on *Data Management*. |

"Initialised" is stored in the database itself (`app_metadata.initialised = '1'`, set in the same
transaction as the first import or edit; databases from the previous version are recognised by their
`import_history` row). A manual re-import is only done when you press **Import into database** on
*Data Management*; the current database is backed up to `database/backups/` first.
To start completely fresh: stop the app, delete `database/supermarket.db`, start the app again.

### 6.1 Database compatibility (databases created by an earlier version)

The `CHECK (observed_count <= 1000)` rule was added to `basket_items` in the review round.
`CREATE TABLE IF NOT EXISTS` never changes an existing table, so a database created **before** that
change still has the old rule. At every start the system checks the stored table definition
(`DatabaseManager.observed_count_limit_state`) and, for an old database:

| Stored data | What happens |
|---|---|
| Every `observed_count` is 1..1000 | The table is upgraded in place: a backup is written to `database/backups/*_before_schema_upgrade_*.db`, then in **one transaction** the rows are copied into a table built from the current `schema.sql`, the old table is replaced and the index recreated. Row count, the sum of `observed_count` and the foreign keys are checked before the commit; on any failure everything is rolled back. Nothing is re-imported, no value or user edit changes and `data_version` stays the same. The sidebar shows "Database schema upgraded ...". |
| Some `observed_count` is above 1000 | Nothing is changed (those rows would break the new rule). A warning is shown and logged; the data can still be used, and new writes are still limited to 1000 by the Python checks. |

A database that is already up to date is not touched. Only this one known schema change is handled;
a database whose schema was changed by hand is not detected. You do **not** need to delete your
database to get the new rule.

## 7. Features

The sidebar has eight pages. The Dashboard, Basket Analytics, Item Relationships and Export pages
also show **Analysis filters** (member, item, specific date, date range, month, year,
minimum/maximum basket size), applied together with **Apply filters** and cleared with
**Reset filters**. Every page shows the current scope.

| Page | What you can do |
|---|---|
| **Dashboard Overview** | Key figures (records, members, items, baskets, basket size statistics, date range), data status and four charts. |
| **Data Management** | Use the default CSV or upload one; choose the duplicate mode; *Load and clean data*; review raw, cleaned and rejected data and the cleaning report; download or save them; import into the database (backup first, confirmation required). |
| **Database and SQL Queries** | Search records; find item names; run 14 predefined read-only SQL queries and see their SQL; write your own read-only SELECT/WITH query; view the schema and integrity checks. |
| **CRUD Operations** | Create, read, update and delete members, items, baskets and basket items (details in section 9). |
| **Basket Analytics** | Items (most/least frequent), members, time trends, basket sizes, repeat purchases, filtered records. |
| **Item Relationships and Recommendations** | Pick an item, Top-K, ranking metric (co-occurrence, confidence or lift) and minimum co-occurrence. The table "Customers whose baskets contained this item also bought..." shows support, confidence and lift; the **recommendation network shows exactly the items in that table** (edges always show co-occurrence counts). A separately labelled **global network** shows the strongest pairs overall. Also: most common pairs, algorithm explanation, timing benchmark. |
| **Export and Reports** | Export all or filtered records, the cleaned dataset and cleaning report, the analytical report (folder or ZIP), six 300-DPI charts, the AI-ready binary matrix and recommendation results. |
| **System Information** | Database status and integrity, duplicate strategy, usage notes, dataset limitations, algorithm summary, configuration and recent log lines. |

**Results stay consistent with the data.** The recommendation table, binary matrix and list of saved
charts are stored together with the database `data_version`, the active filters and (for
recommendations) the item, ranking metric, Top-K and minimum co-occurrence. If the filters change, data
is re-imported or a CRUD edit is made, an old result is discarded with a message and is never shown or
exported as current. The Export page shows the settings that each recommendation result was made with.

## 8. Duplicate policy

| Mode | Effect on the real data |
|---|---|
| **Preserve repeated records** (default) | Every valid row is kept. Repeated (member, date, item) rows are stored once with `observed_count` = number of rows: 38,765 records, 38,006 basket-item rows. |
| **Remove exact duplicates** | One row per (member, date, item): 38,006 records, still 14,963 baskets. |

`observed_count` is how many times a row appears in the file. It is **not** a confirmed purchase quantity.
Every stored `observed_count` must be between **1 and 1000**. This limit is **global**: it applies to
typed values, to imported aggregates and to the result of merging two rows (see section 9). The same
limit is enforced in Python (`MAX_OBSERVED_COUNT`) and by a `CHECK` constraint in the database.

## 9. CRUD operations

| Operation | Rules |
|---|---|
| Create | Member (positive whole number from 1 to 9,223,372,036,854,775,807, the largest SQLite INTEGER; checked as text, never converted through a float), item, basket with its first item, item added to a basket. Duplicates are refused. |
| Read | One basket, all baskets of a member, searches with filters. |
| Update | Observed count; replace an item in one basket; move a basket to another member/date. A clash is refused unless you tick *merge*; a merge that would give an `observed_count` above 1000 is refused **before** any change, with an English message, and the whole transaction is rolled back. |
| Delete | One item or a whole basket after a confirmation tick. Deleting the last item deletes the basket. |

All SQL is parameterised and every write runs in one transaction that increases `data_version`.

## 10. Testing

```bash
python -m unittest discover -s tests -v       # 185 tests
python tools/run_test_report.py               # same tests + evidence/test_results.md and .csv
```

`evidence/test_results.md` lists the Python version, operating system, package versions, the command,
and the number of passed, failed, errored and skipped tests. The 16 interface tests
(`tests/test_user_interface.py`, `tests/test_ui_state.py`) need Streamlit; without it they are
reported as **skipped / not run**, never as passed.

Tests use temporary folders and databases; they never change `database/supermarket.db`, the logs
or the original CSV. The real-data tests compare the system with an **independent recalculation**
(`tools/independent_baseline.py`, plain Python without the `src` package). See `docs/TESTING.md`.

## 11. Evidence generation

```bash
python tools/generate_evidence.py                       # original CSV, preserve mode
python tools/generate_evidence.py --mode remove         # original CSV, remove mode
python tools/generate_evidence.py --database copy.db    # read-only copy of an existing database
python tools/generate_evidence.py --output-dir out      # write outputs to another folder
python tools/independent_baseline.py                    # print the independent baseline as JSON
```

The script builds its own **temporary** database for every run and deletes it afterwards; it never
opens or changes `database/supermarket.db` (the old `--rebuild` option was removed). All outputs of one
run come from one data state, recorded in `evidence/evidence_metadata.json` (source file, SHA-256,
duplicate mode, data_version, package versions). Outputs: `exports/`, `charts/`, `evidence/`
(`analysis_results.md`, `baseline_verification.csv`, `analytics/`, `algorithm/`).

**Repeated runs into the same folders.** Every run first writes into a private staging folder. Only
after the whole run has succeeded are the files moved into place, and `evidence_metadata.json` then
lists every generated file with its SHA-256 (`generated_files`). On the next run:

* a file the previous run generated but this run does not (for example the cleaning report and
  charts 06/08 after switching to an empty database snapshot) is removed **only if it is listed in
  the previous manifest and unchanged** (`removed_stale_files`);
* a listed file that you edited is kept (`kept_modified_files`);
* a file of yours at a path the script needs (for example a chart you saved under the same name) is
  renamed to `<name>.preserved-<timestamp>.<ext>` before the new file is written (`preserved_user_files`);
* any other file (screenshots, notes, timestamped exports, `test_results.*`) is never touched, and
  the folders themselves are never deleted;
* outputs that cannot be produced for this data state are listed with the reason in `not_generated`
  (CSV-only cleaning outputs for a database snapshot, top-item outputs for an empty database, the
  lift of a pair that does not occur);
* if a run fails before the commit, the folders are left exactly as they were; if it fails during
  the commit, the metadata says `"status": "incomplete"` and the next run cleans up.

Charts saved from the interface get a timestamp in their name (`01_top_items_20261212_101500.png`),
so they never collide with the evidence charts.

Package versions are read safely: a package that is not installed is recorded as `Not installed`,
an unreadable one as `Unavailable (<reason>)`; no version is invented. Streamlit is not needed for
evidence generation. If pandas, numpy, matplotlib or networkx is missing, the script stops with
"Missing required Python package(s): ... run: python -m pip install -r requirements.txt".

## 12. Limitations

* The dataset has only a member number, a date and an item name: **no** price, revenue, quantity,
  store, customer attributes, time of day or receipt ID. Purchase records are not sales.
* A basket is "one member on one date"; two shopping trips on the same day cannot be separated.
* Co-occurrence, confidence and lift describe historical **association, not causation**. Lift can be
  unstable for rare pairs; use the minimum co-occurrence setting.
* Tested only on Linux with Python 3.11.18. The Streamlit interface was tested automatically
  (`AppTest`) and through screenshots of the running app; the manual checklist in `docs/TESTING.md`
  has not been completed by a person.
* SQLite allows one writer at a time; the app is designed for a single local user.
* Evidence files written by versions of `tools/generate_evidence.py` **before** the manifest existed
  are unknown to the script: they are kept (or renamed `.preserved-...` when a new file needs the
  name), never deleted automatically.
* Old databases are upgraded only for the `observed_count <= 1000` rule (section 6.1); an old database
  with a stored count above 1000 keeps its old rule.

## 13. Directory structure

```
supermarket_basket_system/
├── app.py                      Streamlit entry point
├── config.json                 Settings (paths, log level, duplicate mode, Top-K, chart DPI)
├── requirements.txt            Third-party packages with tested versions
├── README.md
├── data/
│   ├── Supermarket_dataset_PAI.csv   Original dataset (read only, never modified)
│   └── uploads/                      Timestamped copies of uploaded files
├── database/
│   ├── supermarket.db          SQLite database (created on first run)
│   ├── schema.sql              Tables, keys, constraints and indexes
│   ├── example_queries.sql     Named example queries for the SQL page
│   └── backups/                Backups made before every re-import
├── src/
│   ├── app_config.py           AppConfig – loads and validates config.json
│   ├── validators.py           Shared validation rules (dates, member numbers, counts, names)
│   ├── activity_logger.py      ActivityLogger – activity and error log
│   ├── data_loader.py          DataLoader – reads and checks CSV files
│   ├── data_cleaner.py         DataCleaner – cleaning, duplicate modes, basket IDs, report
│   ├── database_manager.py     DatabaseManager – connections, schema, transactions, read-only SQL guard
│   ├── query_filters.py        BasketFilter – filter conditions -> parameterised SQL CTE
│   ├── basket_repository.py    BasketRepository – import, CRUD, search, initialisation state
│   ├── basket_analytics.py     BasketAnalytics – SQL statistics
│   ├── algorithm_service.py    AlgorithmService – co-occurrence graph, recommendations, AI matrix
│   ├── visualisation_service.py VisualisationService – Matplotlib charts
│   ├── report_exporter.py      ReportExporter – CSV / JSON / ZIP exports
│   ├── system_services.py      SystemServices – creates all services; start-up and import workflow
│   └── user_interface.py       UserInterface – all Streamlit pages, versioned session results
├── tests/                      unittest suite (temporary databases only)
├── tools/
│   ├── generate_evidence.py    Evidence from a temporary database (CSV or database copy)
│   ├── independent_baseline.py Plain-Python recalculation of the dataset baseline
│   └── run_test_report.py      Runs all tests and writes evidence/test_results.md
├── docs/                       Architecture, data cleaning, database, algorithm, testing, traceability, notes
├── exports/                    CSV exports (cleaned data, AI-ready matrix, reports)
├── charts/                     PNG charts (300 DPI)
├── logs/                       activity.log (rotates at 1 MB, keeps 3 old files)
└── evidence/                   Generated results, test results and screenshots
```

All folders the program writes to are created automatically; paths in `config.json` are relative to
the project folder.

## 14. Troubleshooting

| Problem | Solution |
|---|---|
| `ModuleNotFoundError` (streamlit, pandas, …) | Activate `.venv`, then `python -m pip install -r requirements.txt`. |
| `ModuleNotFoundError: No module named 'src'` | Run commands from the project folder. |
| Port already in use | `python -m streamlit run app.py --server.port 8502` |
| "The database is empty: all baskets have been deleted" | Intended: import a CSV on *Data Management* or delete `database/supermarket.db` to start fresh. |
| "The file is missing required column(s)" | The CSV needs `Member_number`, `Date`, `itemDescription`. |
| `database is locked` | Close other programs that have `supermarket.db` open and retry. |

## 15. Further documentation

* `docs/ARCHITECTURE.md` – classes, interactions and design decisions
* `docs/DATA_CLEANING.md` – cleaning rules and their effect on the real data
* `docs/DATABASE.md` – ERD, normalisation, constraints, indexes, initialisation state, SQL guard
* `docs/ALGORITHM.md` – co-occurrence graph, metrics, lift interpretation, Big-O, benchmarks
* `docs/TESTING.md` – test strategy, results, problems found and fixed, manual checklist
* `docs/TRACEABILITY.md` – requirement traceability matrix
* `docs/DEVELOPMENT_NOTES.md` – requirements vs. extensions, change record and AI-assistance record
