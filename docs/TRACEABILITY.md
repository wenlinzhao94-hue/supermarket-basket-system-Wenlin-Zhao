# Requirement Traceability Matrix

> **Source of requirements.** The coursework brief and the marking rubric (.docx) were **not
> available** to me during development: only the CSV file was uploaded. The requirements below
> are taken from the detailed task description you supplied (sections 5–21), which quotes the
> brief's seven Required System Features. Please compare this matrix with the original brief and
> rubric and add any requirement that is missing.
>
> **Final round (2026-12-12):** checked again. The files *PAI WM9QF-15 Individual - Coursework Brief
> and Front Sheet PGT* and *PAI WM9QF-15 PGT 100-Point Student-facing Marking Rubric* are still **not**
> present in the project or the upload folder (only `Supermarket_dataset_PAI.csv` is). The seven
> Required System Features, the nine Expected Deliverables (section 9) and LO1–LO3 below are therefore
> mapped as listed in the student's instructions, not checked against the original documents.

Status values: **Implemented + tested** (automated test passes), **Implemented + evidence**
(verified by generated output or screenshot), **Implemented, manual check** (see manual checklist
in `TESTING.md`). Test IDs refer to `evidence/test_results.md`.

Each of the seven **Required System Features** of the brief (sections 1–7 below) is mapped to the
file, class/method, user-interface feature and the test or evidence that verifies it. Rows marked
*(revised)* were changed by the review-and-fix round described in `DEVELOPMENT_NOTES.md` §4; rows
marked *(final)* were added or changed in the final round (`DEVELOPMENT_NOTES.md` §4.1).

## 1. Software Design and Object-Oriented Programming

| Req ID | Requirement | File | Class / method | UI location | Verification | Test IDs | Status | LO |
|---|---|---|---|---|---|---|---|---|
| R1.1 | Modular structure, one responsibility per module | `src/*.py` | 14 modules, see ARCHITECTURE §2 | – | Code review; import check by running all tests | all | Implemented + tested | LO1 |
| R1.2 | DataLoader class | `data_loader.py` | `DataLoader.load_csv`, `load_uploaded_file`, `validate_columns` | Data Management | Unit tests | LOAD-01…12 | Implemented + tested | LO1, LO2 |
| R1.3 | DataCleaner class | `data_cleaner.py` | `DataCleaner.clean`, `CleaningResult` | Data Management | Unit tests | CLEAN-01…14 | Implemented + tested | LO1, LO2 |
| R1.4 | DatabaseManager class *(final)* | `database_manager.py` | `connect`, `transaction`, `initialise_schema`, `observed_count_limit_state`, `migrate_observed_count_limit`, `run_read_only_query`, `validate_read_only_sql`, `backup`, `integrity_report` | System Information, SQL page | Unit tests | DB-01, 02, 22, 28, 29, 39…42, MIG-01…05 | Implemented + tested | LO1, LO3 |
| R1.5 | BasketRepository class | `basket_repository.py` | import + CRUD + search methods, `is_initialised` | CRUD, Database pages | Unit tests | DB-06…27, 31…38, INIT-01…08 | Implemented + tested | LO1, LO3 |
| R1.6 | BasketAnalytics class | `basket_analytics.py` | `overview`, `item_popularity`, `member_activity`, … | Dashboard, Analytics | Unit tests | ANA-01…13 | Implemented + tested | LO1, LO3 |
| R1.7 | AlgorithmService class | `algorithm_service.py` | `build_graph`, `recommend`, `recommendation_subgraph`, `binary_matrix`, `benchmark` | Recommendations | Unit tests | ALG-01…22 | Implemented + tested | LO1 |
| R1.8 | VisualisationService class | `visualisation_service.py` | six chart methods, `save`, `to_png_bytes` | Dashboard, Analytics, Recommendations, Export | Unit tests + PNGs | VIS-01…05 | Implemented + tested | LO2 |
| R1.9 | ReportExporter class | `report_exporter.py` | `export_dataframe`, `export_cleaning_report`, `export_report_bundle`, `zip_bytes` | Export and Reports | Unit tests | EXP-01…07 | Implemented + tested | LO2 |
| R1.10 | ActivityLogger class | `activity_logger.py` | `log_action`, `log_warning`, `log_error`, `read_recent` | System Information | Integration test checks categories | INT-01, INT-03 | Implemented + tested | LO2 |
| R1.11 | UserInterface class | `user_interface.py` | `UserInterface.run`, `page_*`, `StoredResult`, `_store`, `_current`, `_save_all_charts` | all pages | AppTest | UI-01…15, STATE-01 | Implemented + tested | LO2 |
| R1.12 | Encapsulation, composition, no unnecessary inheritance, no circular imports | `system_services.py` | `SystemServices.build` | – | Code review; all modules import in tests | all | Implemented + tested | LO1 |
| R1.13 | Docstrings and type hints | all `src` files | – | – | Code review | – | Implemented | LO1 |

## 2. Data Loading, Cleaning and Preparation

| Req ID | Requirement | File | Class / method | UI location | Verification | Test IDs | Status | LO |
|---|---|---|---|---|---|---|---|---|
| R2.1 | Load default CSV; keep original unchanged | `data_loader.py`, `system_services.py` | `load_csv`, `prepare_from_path` | Data Management → Default CSV | Byte comparison | LOAD-01, LOAD-12 | Implemented + tested | LO2 |
| R2.2 | Upload a new CSV | `data_loader.py`, `user_interface.py` | `load_uploaded_file`, `save_upload_copy` | Data Management → Upload | Unit test + manual | LOAD-11, M-05 | Implemented + tested | LO2 |
| R2.3 | Missing file, empty file, wrong type, encoding, missing fields | `data_loader.py` | `_read_bytes`, `validate_columns` | Data Management (error box) | Unit tests | LOAD-02…09 | Implemented + tested | LO2 |
| R2.4 | Raw data preview | `user_interface.py` | `page_data_management` (Raw data tab) | Data Management | Screenshot 02 | M-04 | Implemented + evidence | LO2 |
| R2.5 | Null / empty / whitespace / invalid member (incl. range 1…9223372036854775807, no float conversion) / invalid date / missing item detection; rejection reasons; export rejected *(revised)* | `data_cleaner.py`, `validators.py` | `_validate_rows`, `member_number_from_text`, `_missing_value_counts` | Rejected records tab | Unit tests | CLEAN-03…06, CLEAN-15, VAL-03, VAL-04, EXP-02 | Implemented + tested | LO2 |
| R2.6 | Item-name standardisation without merging different items; counts before/after | `validators.py`, `data_cleaner.py` | `normalise_item_name` | Cleaning report | Unit tests + evidence | CLEAN-07, 08; `evidence/standardised_item_names.csv` | Implemented + tested | LO2 |
| R2.7 | Explicit `%d-%m-%Y` parsing, ISO storage, UI date validation | `validators.py`, `data_cleaner.py`, `query_filters.py` | `parse_source_date`, `to_iso`, `BasketFilter.validated` | Filters, CRUD forms | Unit tests | CLEAN-01…03, DB-13, DB-25 | Implemented + tested | LO2 |
| R2.8 | Two duplicate modes, observed_count semantics, report comparison, confirmed switching without accumulation | `data_cleaner.py`, `basket_repository.py` | `PRESERVE_DUPLICATES`, `REMOVE_DUPLICATES`, `import_cleaned_data` | Data Management | Unit + real-data tests | CLEAN-09…11, DB-09, REAL-04, REAL-06, EVD-02 | Implemented + tested | LO2, LO3 |
| R2.9 | Stable basket IDs from member + date; no wrong merging | `validators.py`, `data_cleaner.py`, `schema.sql` | `make_basket_id`, `build_basket_ids`, CHECK constraint | CRUD | Unit tests | CLEAN-12…14, DB-04, DB-05 | Implemented + tested | LO2, LO3 |
| R2.10 | Cleaning report (all listed metrics) displayed and exportable | `data_cleaner.py`, `report_exporter.py` | `CleaningResult.report`, `export_cleaning_report` | Cleaning report tab, Export page | Unit test + evidence | EXP-02, REAL-01; `evidence/cleaning_report.csv` | Implemented + tested | LO2 |
| R2.11 | Before/after previews and cleaned CSV export | `user_interface.py`, `report_exporter.py` | tabs, `export_cleaned_data` | Data Management, Export | Evidence file | `exports/cleaned_supermarket_data.csv` | Implemented + evidence | LO2 |

## 3. SQL Database Design and CRUD Operations

| Req ID | Requirement | File | Class / method | UI location | Verification | Test IDs | Status | LO |
|---|---|---|---|---|---|---|---|---|
| R3.1 | Four related tables with PK, FK, UNIQUE, NOT NULL, CHECK (incl. `observed_count` 1…1000) *(revised)* | `database/schema.sql` | – | SQL page → Schema | Constraint tests | DB-01, 03, 04, 05, 37 | Implemented + tested | LO3 |
| R3.2 | FK enforcement on every connection | `database_manager.py` | `connect` | System Information | PRAGMA check | DB-02 | Implemented + tested | LO3 |
| R3.3 | Appropriate, non-redundant indexes | `schema.sql` | `idx_transactions_date`, `idx_basket_items_item` | Schema tab | `EXPLAIN QUERY PLAN` (DATABASE.md §3) | DB-01 | Implemented + tested | LO3 |
| R3.4 | 3NF | `schema.sql` | – | – | Analysis in DATABASE.md §4 | – | Implemented | LO3 |
| R3.5 | Auto-create DB; first import once only; no automatic re-import after the user deleted all data; failed import rolled back; persistence across restarts; confirmation + backup before replacing *(revised)* | `system_services.py`, `basket_repository.py` | `initialise` (`startup_state`), `is_initialised`, `_bump_version`, `import_cleaned_data`, `import_prepared`, `backup` | Data Management; empty-database message | Unit tests, AppTest, screenshot 10 | DB-06…10, INIT-01…08, UI-03, UI-14 | Implemented + tested | LO3 |
| R3.6 | Create member / item / basket / basket item with valid observed_count | `basket_repository.py` | `add_member`, `add_item`, `create_basket`, `add_item_to_basket` | CRUD → Add Record | Unit + AppTest | DB-11…13, UI-06 | Implemented + tested | LO3 |
| R3.7 | Read: browse, by member, item, date, date range, basket ID, basket size | `basket_repository.py` | `search_records`, `search_baskets`, `get_basket`, `search_item_names` | CRUD → View, Database → Browse | Unit tests | DB-23, 24, 26 | Implemented + tested | LO3 |
| R3.8 | Update item record (one basket only), observed_count, member/date with conflict handling; merges checked against the global limit of 1000 before any change *(revised)* | `basket_repository.py` | `update_observed_count`, `replace_basket_item`, `move_basket` | CRUD → Update Record | Unit tests | DB-14…18, DB-33…36 | Implemented + tested | LO3 |
| R3.9 | Delete item / basket with preview and confirmation; no empty baskets, orphans or invalid FKs | `basket_repository.py`, `user_interface.py` | `delete_basket_item`, `delete_basket`, `_crud_delete` | CRUD → Delete Record | Unit + AppTest | DB-19, 20, UI-07 | Implemented + tested | LO3 |
| R3.10 | Consistency of statistics, charts, graph, filters and stored session results (recommendation, matrix, saved charts) after CRUD, re-import or filter change *(revised)* | `basket_repository.py`, `user_interface.py` | `_bump_version`, cached functions keyed by `data_version`, `StoredResult.matches`, `_current` | all; Export page | Integration tests + AppTest | DB-21, ANA-13, INT-02, ALG-15, STATE-01, UI-09, UI-11…13 | Implemented + tested | LO2, LO3 |
| R3.11 | SQL features: SELECT/INSERT/UPDATE/DELETE/WHERE/JOIN/GROUP BY/HAVING/ORDER BY/COUNT/SUM/AVG/DISTINCT/BETWEEN/LIMIT, subqueries, CTEs | `basket_analytics.py`, `basket_repository.py`, `query_filters.py`, `example_queries.sql` | see DATABASE.md §6 | SQL page | Unit tests run the SQL | ANA-01…13, DB-01…42 | Implemented + tested | LO3 |
| R3.12 | Parameterised queries; SQL-injection safety | all data-access code | `?` placeholders; `search_item_names` escaping | Database page | Unit + AppTest | DB-27, UI-08 | Implemented + tested | LO3 |
| R3.13 | `schema.sql` and `example_queries.sql` | `database/` | `load_named_queries` | SQL page → Predefined | Every query runs | DB-30 | Implemented + tested | LO3 |
| R3.15 | Databases created by the earlier schema (no `observed_count <= 1000` CHECK) are detected and upgraded in place: backup, one transaction, rows/sum/FK verified, rollback on failure, no re-import, user edits and `data_version` kept; not upgraded (warning) if a stored count exceeds 1000 *(final)* | `database_manager.py`, `system_services.py` | `observed_count_limit_state`, `migrate_observed_count_limit`, `SystemServices.initialise` (`schema_status`) | Sidebar start-up caption | Unit tests; run on a copy of the real pre-fix database | MIG-01…05 | Implemented + tested | LO3 |
| R3.14 | Predefined read-only queries with SQL shown; protected custom SQL: tokenising validator (string literals and comments never checked or changed, one statement only), `mode=ro`, `query_only`, SQLite authorizer *(revised)* | `database_manager.py`, `user_interface.py` | `run_read_only_query`, `validate_read_only_sql`, `_sql_code_only`, `_read_only_authorizer`, `connect_read_only` | SQL page | Unit + AppTest | DB-28, 29, 39…42, UI-08 | Implemented + tested | LO3 |

## 4. Basket Analytics and AI-Ready Insights

| Req ID | Requirement | File | Class / method | UI location | Verification | Test IDs | Status | LO |
|---|---|---|---|---|---|---|---|---|
| R4.1 | Overview statistics (records, members, items, baskets, mean/median/min/max size, date range); COUNT vs SUM distinction; empty database handled | `basket_analytics.py` | `overview`, `basket_sizes` | Dashboard | Unit + real data + independent baseline | ANA-01, 02, REAL-02, REAL-06, INIT-03, UI-02 | Implemented + tested | LO2, LO3 |
| R4.2 | Item popularity (most/least, records, baskets, %); Top-N choice; stable ties | `basket_analytics.py` | `item_popularity` | Analytics → Items | Unit tests | ANA-03, 04 | Implemented + tested | LO2, LO3 |
| R4.3 | Member activity, baskets vs records, average size, repeat items, repeat frequency | `basket_analytics.py` | `member_activity`, `repeat_purchases`, `repeat_purchase_by_item`, `repeat_purchase_summary` | Analytics → Members / Repeat purchases | Unit tests | ANA-05, 06 | Implemented + tested | LO2, LO3 |
| R4.4 | Daily/monthly baskets and records, yearly comparison, item monthly trend; chronological order; zero-filling marked | `basket_analytics.py` | `daily_activity`, `monthly_activity`, `yearly_comparison`, `item_monthly_trend` | Analytics → Time trends | Unit tests | ANA-07, 08, 09 | Implemented + tested | LO2, LO3 |
| R4.5 | Basket size distribution, stats, largest baskets with items, distinct items | `basket_analytics.py` | `basket_size_distribution`, `largest_baskets` | Analytics → Basket size | Unit tests | ANA-02, 12 | Implemented + tested | LO2, LO3 |
| R4.6 | Common pairs: counted once per basket, no mirrored or self pairs, % of baskets | `algorithm_service.py`, `basket_analytics.py` | `top_pairs`, `item_pairs_sql` | Recommendations | Unit + real data | ANA-11, ALG-03, ALG-13, REAL-03 | Implemented + tested | LO1, LO3 |
| R4.7 | Filters: member, item, date, range, size, month, year, combinable; whole-basket item scope; scope shown; invalid/no-match handling; Reset; filtered export equals the filter | `query_filters.py`, `user_interface.py` | `BasketFilter`, `_sidebar_filters`, `_scope_banner` | Sidebar | Unit + AppTest | DB-23…26, ANA-10, UI-04, UI-05, REAL-08 | Implemented + tested | LO2, LO3 |

## 5. Data Structures and Algorithms

| Req ID | Requirement | File | Class / method | UI location | Verification | Test IDs | Status | LO |
|---|---|---|---|---|---|---|---|---|
| R5.1 | Weighted undirected co-occurrence graph incl. isolated nodes, built by explicit Python code; empty graph / isolated node / missing pair safe | `algorithm_service.py` | `load_baskets`, `build_graph`, `pair_metrics` | Recommendations (summary metrics) | Unit tests | ALG-01…03, 06, 08, 20…22 | Implemented + tested | LO1 |
| R5.2 | Real-data correctness (167 nodes, 6,260 edges, 222/209/174), compared with an independent recalculation | `algorithm_service.py`, `tools/independent_baseline.py` | `build_from_database`, `compute_baseline` | Recommendations | Real-data tests | REAL-03, REAL-06, EVD-01 | Implemented + tested | LO1 |
| R5.3 | Related-item recommendation: support, confidence, lift (incl. lift < 1 interpretation); sort options; minimum co-occurrence; unknown item; no neighbours; Top-K | `algorithm_service.py` | `recommend`, `pair_metrics` | Recommendations form | Unit tests | ALG-04, 05, 07, 09…11, 19 | Implemented + tested | LO1 |
| R5.4 | Disclaimer (association, not ML, not causation) | `user_interface.py` | `page_recommendations` | Recommendations | Screenshot 06 | – | Implemented + evidence | LO1 |
| R5.5 | Big-O analysis, runtime measurement separate from theory, Graph vs Heap vs Tree | `docs/ALGORITHM.md`, `algorithm_service.py` | `benchmark` | Recommendations → expander | Benchmark test + evidence | ALG-16; `evidence/algorithm/graph_build_benchmark.csv` | Implemented + tested | LO1 |
| R5.6 | AI-ready binary matrix (basket ID as index, 0/1 only, from DB; discarded when data or filters change) | `algorithm_service.py`, `report_exporter.py`, `user_interface.py` | `binary_matrix`, `StoredResult` | Export → AI-ready matrix | Unit tests + evidence | EXP-05, 06, REAL-07, UI-12; `exports/ai_ready_basket_matrix.csv` | Implemented + tested | LO1, LO2 |

## 6. Presentation, Visualisation and Output

| Req ID | Requirement | File | Class / method | UI location | Verification | Test IDs | Status | LO |
|---|---|---|---|---|---|---|---|---|
| R6.1 | Eight Streamlit pages, all buttons wired to real functions; English message on an empty database | `user_interface.py` | `run`, `page_*` | sidebar | AppTest + screenshots | UI-01…14; `evidence/screenshots/01…10` | Implemented + tested | LO2 |
| R6.2 | No repeated import/reset/CRUD on rerun; cache invalidation after writes | `app.py`, `user_interface.py` | `load_services` (`cache_resource`), `cached_*` keyed by `data_version` | – | AppTest | UI-03, DB-21 | Implemented + tested | LO2 |
| R6.3 | Six charts (Top items, monthly, top members, basket size, pairs, network) with titles, axes, units, sorting, scope, empty-state, 300-DPI PNG | `visualisation_service.py` | `top_items_chart` … `network_chart`, `save` | Dashboard, Analytics, Recommendations, Export | Unit tests + PNGs | VIS-01…05; `charts/01…08` | Implemented + tested | LO2 |
| R6.4 | Network chart readable; recommendation network = exactly the recommendation table (same ranking, Top-K, minimum); edges = co-occurrence count, stated in legend and caption; empty table → message, no chart; separately labelled global network *(revised)* | `algorithm_service.py`, `visualisation_service.py`, `user_interface.py` | `recommendation_subgraph`, `strongest_subgraph`, `network_chart(note=…)`, `recommendation_note` | Recommendations | Unit tests, AppTest, PNG evidence | VIS-01, VIS-05, ALG-17, ALG-18, UI-10; `charts/06`, `charts/07`, screenshot 09 | Implemented + tested | LO2 |

## 7. Extension Features

| Req ID | Requirement | File | Class / method | UI location | Verification | Test IDs | Status | LO |
|---|---|---|---|---|---|---|---|---|
| R7.1 | Filtered data export | `report_exporter.py`, `user_interface.py` | `export_dataframe` | Export; Analytics → Filtered records | Unit test | EXP-01 | Implemented + tested | LO2 |
| R7.2 | Analytical report export (overview, items, members, monthly, sizes, pairs, recommendations with their settings; a stale recommendation is never included) | `report_exporter.py`, `user_interface.py` | `export_report_bundle`, `zip_bytes`, `_report_tables` | Export → Analytical report | Unit test + evidence | EXP-03, EXP-07, UI-11; `evidence/analytics/` | Implemented + tested | LO2 |
| R7.3 | Activity logging (all listed categories, no full member data) | `activity_logger.py` | `ActivityLogger` | System Information (recent log) | Integration tests | INT-01, INT-03; `logs/activity.log` | Implemented + tested | LO2 |
| R7.4 | Invalid input handling (all listed cases) | `validators.py`, loader, repository, UI | `ValidationError` and other exceptions; `_run_safely` | every form | Unit + AppTest | LOAD-02…08, CLEAN-03…06, DB-13, 25, 27, 28, VAL-01, UI-05 | Implemented + tested | LO2 |
| R7.5 | Editable basket records | `basket_repository.py` | CRUD methods | CRUD page | Unit tests | DB-11…20 | Implemented + tested | LO2, LO3 |
| R7.6 | Configuration file | `config.json`, `app_config.py` | `AppConfig.load`, `validate` | System Information | Unit tests | CFG-01…03 | Implemented + tested | LO2 |
| R7.7 | Unit testing | `tests/` | 185 tests | – | `python -m unittest discover -s tests -v` | all | Implemented + tested | LO2 |
| R7.9 | Reproducible evidence from a separate database, never the user database; staged outputs committed only after success; manifest of generated files (SHA-256) so stale files of earlier runs are removed and user files never deleted; `not_generated` reasons; metadata status *(revised, final)* | `tools/generate_evidence.py`, `tools/independent_baseline.py` | `generate_evidence`, `commit_outputs`, `read_previous_manifest`, `compute_baseline` | – | Evidence tests; `evidence/evidence_metadata.json`, `evidence/baseline_verification.csv` | EVD-01…16 | Implemented + tested | LO2 |
| R7.10 | Safe environment reporting: package versions never crash or are invented; missing core package → clear message; UI tests skipped (not passed) without Streamlit; test report records OS, Python, versions, command and counts *(final)* | `tools/environment_info.py`, `tools/run_test_report.py`, `tests/test_user_interface.py`, `tests/test_ui_state.py` | `package_version`, `package_versions`, `missing_core_packages`, `core_dependency_error` | – | Unit tests; real run without Streamlit; `evidence/test_results.md` | ENV-01…06 | Implemented + tested | LO2 |
| R7.8 | README | `README.md` | – | – | Commands verified in the development container | – | Implemented | LO2 |

## 8. Learning-outcome evidence summary

| LO | Evidence in this project |
|---|---|
| **LO1** – software engineering, OOP, algorithms, data structures | 12 single-responsibility classes connected by composition (`SystemServices`); frozen dataclasses (`AppConfig`, `BasketFilter`) and result objects (`CleaningResult`, `GraphBuildResult`, `RecommendationResult`); custom exception hierarchy; weighted adjacency-dict graph built with `defaultdict(set)` + `itertools.combinations`; support/confidence/lift ranking with stable tie-breaks; Big-O analysis and measured benchmark (`docs/ALGORITHM.md`); comparison with heap/tree/matrix; tests ALG-01…16, REAL-03. |
| **LO2** – Python programming | Complete working Streamlit application; pandas cleaning with explicit date parsing; robust file/encoding handling; validation module; exceptions turned into user messages; logging; JSON configuration; pathlib-only paths; exports (CSV/JSON/ZIP/PNG); session state and caching; 185 automated tests incl. headless UI tests; evidence scripts. |
| **LO3** – SQL and databases | 3NF schema with PK, FK (CASCADE/RESTRICT), UNIQUE, NOT NULL and CHECK constraints; two verified indexes; transactions with rollback; idempotent batch import; full CRUD with conflict handling; parameterised SQL with CTEs, subqueries, self-joins, HAVING, BETWEEN; read-only query page with four safeguards (tokenising validator, `mode=ro`, `query_only`, authorizer); persistent initialisation state; tests DB-01…42, INIT-01…08, ANA-01…13. |

## 9. Expected deliverables

Status of the nine Expected Deliverables as listed in the student's instructions (the brief itself was
not available, see the note at the top).

| # | Deliverable | Where in the project | How it was produced / verified | Status |
|---|---|---|---|---|
| D1 | Python source code | `app.py`, `src/` (14 modules), `tools/` | Runs in a clean virtual environment from `requirements.txt`; 185 automated tests pass (`evidence/test_results.md`) | Provided |
| D2 | Database file or SQL schema | `database/schema.sql`, `database/supermarket.db` | Database created by the application from the original CSV; `integrity_check` = ok, 0 foreign-key violations; schema compatibility in README §6.1 | Provided |
| D3 | Cleaned dataset or exported records | `exports/cleaned_supermarket_data.csv`, `exports/rejected_records.csv`, `evidence/cleaning_report.csv/.json` | Generated by `tools/generate_evidence.py` (listed in the manifest of `evidence/evidence_metadata.json`) | Provided |
| D4 | Screenshots | `evidence/screenshots/01…10` | Captured from the running Streamlit app with Playwright (no simulated images); UI layout unchanged in the final round, so not retaken | Provided |
| D5 | Example SQL queries and outputs | `database/example_queries.sql`; `evidence/analytics/item_pairs_sql_top20.csv` and other analytics CSVs; SQL page (screenshot 03) | DB-30 runs every predefined query; outputs regenerated by the evidence script | Provided |
| D6 | Example charts and analytical summaries | `charts/01…08`, `evidence/analysis_results.md`, `evidence/analytics/` | Generated from one temporary evidence database; 36/36 checks MATCH | Provided |
| D7 | Evidence of the data structure and algorithm | `docs/ALGORITHM.md`, `evidence/algorithm/` (graph top pairs, recommendations, benchmark), `exports/ai_ready_basket_matrix.csv` | ALG-01…22, REAL-03, REAL-06; independent recalculation `tools/independent_baseline.py` | Provided |
| D8 | Reflective report | – | **Not written** (must be the student's own work). Objective material that can be used: `docs/DEVELOPMENT_NOTES.md` (change records, limitations, AI-use record), `docs/TESTING.md`, `evidence/test_results.md` | Not provided (student task) |
| D9 | README | `README.md` | Commands verified in the Linux development container | Provided |

