# Software Architecture

## 1. Overview

The system is a layered, modular Python application. Each module has one responsibility, and
objects are connected by **composition** (a service receives the objects it needs in its
constructor). There is no inheritance between the main classes, because none of them is a
special case of another; inheritance is used only for the small exception hierarchy.

```
┌──────────────────────────────── Presentation ────────────────────────────────┐
│ app.py  →  UserInterface (Streamlit pages, forms, session state, caching)     │
└───────────────────────────────────────┬──────────────────────────────────────┘
                                        │ uses
┌──────────────────────────────── Services ────────────────────────────────────┐
│ SystemServices (composition root + import workflow)                           │
│   DataLoader → DataCleaner        BasketAnalytics      AlgorithmService      │
│   VisualisationService            ReportExporter       ActivityLogger        │
└───────────────────────────────────────┬──────────────────────────────────────┘
                                        │ parameterised SQL
┌──────────────────────────────── Data access ─────────────────────────────────┐
│ BasketRepository (import, CRUD, search)   BasketFilter (scope CTE)            │
│ DatabaseManager (connections, transactions, schema, read-only queries)       │
└───────────────────────────────────────┬──────────────────────────────────────┘
                                        │
                           SQLite: database/supermarket.db
```

## 2. Classes and responsibilities

| Class (file) | Responsibility | Collaborators |
|---|---|---|
| `AppConfig` (`app_config.py`) | Load `config.json`, resolve relative paths, validate values, create folders. Frozen dataclass (read-only). | used by `SystemServices` |
| `ActivityLogger` (`activity_logger.py`) | Timestamped activity/error log with action categories (DATA_LOAD, DATA_CLEAN, DATA_IMPORT, DB_QUERY, CRUD_*, FILTER, EXPORT, ALGORITHM, CHART, ERROR). Rotating file, one handler per file even when Streamlit re-runs. | every service |
| `DataLoader` (`data_loader.py`) | Check that a file exists, is a non-empty `.csv`, decodes (UTF-8/BOM, then Windows-1252), parses, has the three required columns and at least one row. Reads everything as text. Never writes to the source file. | `ActivityLogger` |
| `DataCleaner` (`data_cleaner.py`) | Detect nulls/empty/whitespace values, validate member numbers and dates (`%d-%m-%Y`), standardise item names, record rejection reasons, apply the duplicate mode, build basket IDs, aggregate `observed_count`, produce the cleaning report. Returns a `CleaningResult`. | `validators` |
| `validators` (module) | Shared rules: `normalise_item_name`, `validate_member_number` / `member_number_from_text` (1…2^63−1, exact integers), `MAX_OBSERVED_COUNT` (global limit 1000), `parse_source_date`, `parse_iso_date`, `validate_observed_count`, `make_basket_id`, `validate_positive_int`. | cleaner, repository, filters, UI |
| `DatabaseManager` (`database_manager.py`) | Open connections (foreign keys ON), transactions with commit/rollback, schema creation and the one-time upgrade of an old `basket_items` CHECK (`migrate_observed_count_limit`), query helpers, read-only connection for user SQL, backups, integrity checks, query library parsing. | `ActivityLogger` |
| `BasketFilter` (`query_filters.py`) | Immutable filter value object: validates user conditions and turns them into the `scope` CTE (list of selected basket IDs) with `?` parameters. | repository, analytics, algorithms |
| `BasketRepository` (`basket_repository.py`) | Replace-style import in one transaction; Create/Read/Update/Delete for members, items, baskets and basket items (merges checked against the observed_count limit); searches; `data_version` counter for cache invalidation; persistent `initialised` state (`is_initialised`). | `DatabaseManager`, `BasketFilter` |
| `BasketAnalytics` (`basket_analytics.py`) | SQL statistics for any filter scope: overview, item popularity, members, repeat purchases, daily/monthly/yearly trends, basket sizes, largest baskets, SQL pair cross-check. | `DatabaseManager`, `BasketFilter` |
| `AlgorithmService` (`algorithm_service.py`) | Build the weighted co-occurrence graph, graph summary, top pairs, support/confidence/lift, Top-K recommendations, plot subgraphs (`recommendation_subgraph` = exactly the table rows; `strongest_subgraph` = global view), AI-ready binary matrix, timing benchmark. | `DatabaseManager`, NetworkX |
| `VisualisationService` (`visualisation_service.py`) | Six required charts (+ item trend), one consistent style, empty-data handling, 300-DPI PNG output, memory clean-up. | Matplotlib, NetworkX |
| `ReportExporter` (`report_exporter.py`) | Timestamped CSV exports, cleaning report CSV+JSON, report bundles, ZIP for downloads, safe file names. | `ActivityLogger` |
| `SystemServices` (`system_services.py`) | Composition root: builds every service from `AppConfig`; first-run initialisation; load → clean → backup → import workflow; duplicate-import detection (SHA-256 + mode). | all services |
| `UserInterface` (`user_interface.py`) | Streamlit pages, forms, confirmations, filters, session state and cached queries. Results kept between reruns (recommendation, matrix, saved charts) are wrapped in `StoredResult` with the data_version, filter key and parameters and discarded when they no longer match. Contains no SQL and no business rules. | `SystemServices` |

Exceptions: `ConfigError`, `DataLoadError`, `ValidationError` (subclass of `ValueError`),
`DatabaseError`, `RepositoryError` → `RecordNotFoundError`, `DuplicateRecordError`,
`BasketConflictError`, `UnknownItemError` (subclass of `ValidationError`), `ExportError`.
The interface catches these and shows their English message; anything unexpected is logged
and shown as a short error instead of crashing the page.

## 3. Class diagram

```mermaid
classDiagram
    direction LR
    class SystemServices {
      +config: AppConfig
      +initialise(auto_import)
      +prepare_from_path(path, mode) PreparedDataset
      +prepare_from_upload(bytes, name, mode) PreparedDataset
      +import_prepared(prepared, make_backup)
      +is_same_as_last_import(prepared) bool
    }
    class UserInterface { +run() ; page_*() }
    class DataLoader { +load_csv(path) ; +load_uploaded_file(bytes, name) }
    class DataCleaner { +clean(raw) CleaningResult }
    class CleaningResult { valid_records ; basket_items ; rejected_records ; report }
    class DatabaseManager { +connect() ; +transaction() ; +initialise_schema() ; +run_read_only_query(sql) ; +backup() }
    class BasketRepository { +import_cleaned_data() ; +create_basket() ; +update_observed_count() ; +move_basket() ; +delete_basket() ; +search_records(filter) }
    class BasketFilter { +validated() ; +scope_cte() (sql, params) }
    class BasketAnalytics { +overview(filter) ; +item_popularity() ; +member_activity() ; +monthly_activity() ; +basket_size_distribution() }
    class AlgorithmService { +build_graph(baskets) ; +build_from_database(filter) ; +recommend(graph, item, k, sort, min) ; +binary_matrix(filter) }
    class VisualisationService { +top_items_chart() ; +monthly_activity_chart() ; +network_chart() ; +save() }
    class ReportExporter { +export_dataframe() ; +export_cleaning_report() ; +zip_bytes() }
    class ActivityLogger { +log_action() ; +log_error() }
    UserInterface --> SystemServices
    SystemServices *-- DataLoader
    SystemServices *-- DatabaseManager
    SystemServices *-- BasketRepository
    SystemServices *-- BasketAnalytics
    SystemServices *-- AlgorithmService
    SystemServices *-- VisualisationService
    SystemServices *-- ReportExporter
    SystemServices *-- ActivityLogger
    SystemServices ..> DataCleaner : creates per run
    DataCleaner ..> CleaningResult
    BasketRepository --> DatabaseManager
    BasketAnalytics --> DatabaseManager
    AlgorithmService --> DatabaseManager
    BasketRepository ..> BasketFilter
    BasketAnalytics ..> BasketFilter
    AlgorithmService ..> BasketFilter
```

## 4. Main interactions

**Import (Data Management page)**

```mermaid
sequenceDiagram
    participant U as UserInterface
    participant S as SystemServices
    participant L as DataLoader
    participant C as DataCleaner
    participant D as DatabaseManager
    participant R as BasketRepository
    U->>S: prepare_from_path / prepare_from_upload(mode)
    S->>L: load_csv() – checks file, encoding, columns
    S->>C: clean(raw) – validate, standardise, dedupe, basket IDs, aggregate
    C-->>U: CleaningResult (previews + report)
    U->>U: user ticks "I understand ..." and presses Import
    U->>S: import_prepared(make_backup=True)
    S->>D: backup() (if data exists)
    S->>R: import_cleaned_data() – DELETE + executemany INSERT in ONE transaction
    R->>D: transaction(): commit, or rollback on any error
```

**Analysis request (any analysis page)**: the user's sidebar choices become a validated
`BasketFilter`; `BasketFilter.scope_cte()` gives a `scope` CTE; `BasketAnalytics` and
`AlgorithmService` join their SQL to `scope`, so every table, chart and recommendation on the
page describes the same baskets. Results are cached with Streamlit using the key
`(data_version, filter)`; every database write increments `data_version`, so the next run
recomputes automatically.

**CRUD**: each form calls one repository method; the method validates input, runs its SQL in
one transaction (with existence and conflict checks), increments `data_version` and logs the
action. Because Streamlit buttons and form submits are `True` for exactly one script run,
re-runs and page switches never repeat a write.

## 5. Changes to the suggested file structure (and why)

| Addition | Reason |
|---|---|
| `src/app_config.py` | One place to load/validate `config.json` and resolve relative paths (no hard-coded paths anywhere). |
| `src/validators.py` | The same date, member, count and name rules are needed by the cleaner, repository, filters and UI; one module avoids four different implementations. |
| `src/query_filters.py` | Filters are shared by search, analytics, algorithms and exports. Building the SQL once guarantees a consistent scope and keeps user values parameterised. |
| `src/system_services.py` | Composition root and import workflow; lets the UI, `tools/` scripts and tests build the system identically, and keeps `user_interface.py` free of business logic. |
| `tests/helpers.py`, `test_config.py`, `test_visualisation.py`, `test_integration.py`, `test_user_interface.py` | Shared temporary-system fixture, plus test groups that the brief asks for (visualisation, integration, interface) in their own files. |
| `tools/generate_evidence.py`, `tools/run_test_report.py`, `tools/environment_info.py` | Reproducible generation of real results (staged, committed with a manifest of generated files) and of the test-result table; safe reading of package versions. |
| `docs/` | Technical documentation for the report. |
| `data/uploads/`, `database/backups/` | Uploaded files are copied (originals untouched) and the database is backed up before re-import. |

## 6. Key design decisions

| Decision | Reason | Alternative considered |
|---|---|---|
| Basket = member + date, ID `B<member>-<YYYYMMDD>` | The only grouping the data supports; deterministic so it can be rebuilt. A CHECK constraint keeps ID, member and date consistent. | Surrogate integer ID: hides the meaning and can drift after re-imports. |
| `observed_count` in `basket_items` | Keeps 3NF (one row per basket-item) while not losing repeated rows. | One row per raw record: duplicates the key and complicates co-occurrence. |
| Import replaces data in one transaction | Re-importing gives the same database (idempotent) and never half-imports. Backup first. | Merge/append: would double counts when re-run. |
| Short-lived connection per operation | Safe for Streamlit's threads; `PRAGMA foreign_keys = ON` set every time; no leaked connections. | One long-lived connection: thread-safety problems. |
| SQL for aggregation, pandas for small steps (median, zero-filling dates), Python for the graph | Shows real SQL use; SQLite has no MEDIAN; the graph algorithm must be visible Python. | Load everything into pandas: hides SQL and uses more memory. |
| `data_version` counter for cache invalidation | Robust across reruns and restarts; any write refreshes analytics. | `st.cache_data.clear()` after writes: easy to forget one place. |
| Read-only SQL page with four safeguards | Tokenising single-statement/keyword check that ignores string literals and comments and never alters the query + `mode=ro` connection + `PRAGMA query_only` + SQLite authorizer. | Free SQL on the main connection: unsafe. |

## 7. Non-functional requirements

| Requirement | How it is met |
|---|---|
| Usability | Plain-English labels, scope banner on every analysis page, help texts, confirmations, clear error messages, no SQL/Python knowledge needed. |
| Maintainability | One class per responsibility, type hints, docstrings, shared validators, no circular imports (dependency direction UI → services → repository → database). |
| Reliability | Constraints (PK, FK, UNIQUE, NOT NULL, CHECK), transactions with rollback, backups before re-import, persistent initialisation state, 185 automated tests. |
| Efficiency | Batch `executemany` import (load + clean + import of 38,765 rows took about 0.4 s in the development container), SQL aggregation, two targeted indexes, cached results, graph construction about 40 ms (see `evidence/analysis_results.md`). |
| Scalability | Cost grows with Σkᵢ² (pairs) and rows; SQLite comfortably handles millions of rows. Larger data could move to PostgreSQL (same SQL) and incremental graph updates. |
| Reproducibility | Explicit date format, deterministic IDs, stable sort tie-breaks, fixed layout seed for network charts, `generate_evidence.py` rebuilds all results from a temporary database (never the user database) and records the data state in `evidence_metadata.json`. |
| Data integrity | 3NF schema, FKs enforced on every connection, no empty baskets (last-item delete removes basket), conflict detection on updates. |
| Security | All external values passed as `?` parameters; LIKE wildcards escaped; read-only connection for user SQL; logs avoid full transaction contents. |

## 8. External libraries

| Library | Used for | Why |
|---|---|---|
| pandas | CSV parsing, vectorised cleaning, `read_sql_query`, small aggregations, exports | Standard, fast for 38k rows, easy to explain. |
| sqlite3 (std lib) | Relational database | File-based, no server or installation, full SQL with constraints and CTEs. |
| Streamlit | Interactive web UI | Pure Python, quick to build forms/tables/charts, runs locally. |
| Matplotlib | Static, exportable charts | Full control over labels/sorting; PNG at 300 DPI for the report. |
| NetworkX | Graph data structure (adjacency dict) and graph layouts for drawing | Reliable graph container and layout; the algorithm itself is written explicitly. |
| itertools / collections | `combinations` for pairs; `defaultdict(set)` for grouping | Clear, efficient standard tools. |
| logging, unittest, pathlib, json | Logging, tests, cross-platform paths, configuration | Standard library; nothing extra to install. |
