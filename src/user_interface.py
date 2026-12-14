"""Streamlit user interface.

The ``UserInterface`` class only handles presentation and user interaction;
all data work is delegated to the service objects in ``SystemServices``.

Streamlit re-runs this script after every click. To stay safe:
* the services (and the first-run import) are created once with
  ``st.cache_resource`` in ``app.py``;
* every write happens only inside ``if st.button(...)`` or a submitted form,
  which is True for exactly one run, so a write is never repeated;
* cached results include the database ``data_version`` in their key, so any
  import or CRUD change automatically refreshes tables, charts and graphs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable

import pandas as pd
import streamlit as st

from src.algorithm_service import SORT_OPTIONS, GraphBuildResult
from src.basket_repository import RepositoryError
from src.data_cleaner import DUPLICATE_MODES
from src.data_loader import DataLoadError
from src.database_manager import DatabaseError
from src.query_filters import FULL_BASKET, ITEM_SCOPES, MATCHING_ITEMS, BasketFilter
from src.report_exporter import ExportError
from src.system_services import PreparedDataset, SystemServices
from src.validators import ValidationError, parse_iso_date

USER_ERRORS = (ValidationError, RepositoryError, DatabaseError, DataLoadError, ExportError)

PAGES = [
    "Dashboard Overview",
    "Data Management",
    "Database and SQL Queries",
    "CRUD Operations",
    "Basket Analytics",
    "Item Relationships and Recommendations",
    "Export and Reports",
    "System Information",
]
FILTER_PAGES = {
    "Dashboard Overview",
    "Basket Analytics",
    "Item Relationships and Recommendations",
    "Export and Reports",
}
MONTH_NAMES = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]


@dataclass(frozen=True)
class StoredResult:
    """A result kept in session state together with the state it was made from.

    Results such as the last recommendation table, the AI-ready matrix and
    the list of saved chart files are only valid for one database
    ``data_version``, one filter (``filter_key``) and, for recommendations,
    one set of algorithm parameters. ``matches`` tells the interface whether
    the result still describes the current data, so an out-of-date result is
    never shown or exported as if it were current.
    """

    data: Any
    data_version: int
    filter_key: tuple
    filter_description: tuple[str, ...] = ()
    parameters: tuple = ()
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    def matches(self, data_version: int, filter_key: tuple, parameters: tuple | None = None) -> bool:
        """True when the result was produced from exactly this state."""
        if self.data_version != data_version or self.filter_key != filter_key:
            return False
        return parameters is None or self.parameters == parameters

    def stale_reason(self, data_version: int, filter_key: tuple) -> str:
        """Plain-English reason why the result no longer matches, or ''."""
        reasons = []
        if self.data_version != data_version:
            reasons.append("the database changed (import or CRUD edit)")
        if self.filter_key != filter_key:
            reasons.append("the filters changed")
        return " and ".join(reasons)


# ---------------------------------------------------------------------------
# Cached data access. ``_services`` starts with "_" so Streamlit does not hash
# it; ``version`` (the database data_version) and the filter key do the
# invalidation.
# ---------------------------------------------------------------------------
@st.cache_data(show_spinner=False, max_entries=64)
def cached_overview(
    _services: SystemServices, version: int, key: tuple, _flt: BasketFilter
) -> dict[str, Any]:
    return _services.analytics.overview(_flt)


@st.cache_data(show_spinner=False, max_entries=128)
def cached_analysis(
    _services: SystemServices, version: int, method: str, key: tuple, _flt: BasketFilter, **kwargs: Any
) -> pd.DataFrame:
    return getattr(_services.analytics, method)(basket_filter=_flt, **kwargs)


@st.cache_data(show_spinner=False, max_entries=16)
def cached_graph(_services: SystemServices, version: int, key: tuple, _flt: BasketFilter) -> GraphBuildResult:
    return _services.algorithms.build_from_database(_flt)


@st.cache_data(show_spinner=False, max_entries=8)
def cached_item_names(_services: SystemServices, version: int, purchased_only: bool) -> list[str]:
    return _services.repository.list_item_names(purchased_only)


@st.cache_data(show_spinner=False, max_entries=8)
def cached_years(_services: SystemServices, version: int) -> list[int]:
    return _services.repository.available_years()


def recommendation_note(sort_by: str, top_k: int, min_count: int) -> str:
    """Chart caption that states how the items in a recommendation network were chosen."""
    return (
        f"Items shown: Top-{top_k} ranked by {SORT_OPTIONS[sort_by].lower()}, minimum co-occurrence {min_count}. "
        "Edge width/label = co-occurrence count (baskets with both items)."
    )


class UserInterface:
    """Build and run every page of the Streamlit application."""

    def __init__(self, services: SystemServices, startup_message: str = "") -> None:
        self.services = services
        self.startup_message = startup_message
        self._init_state()

    # ================================================================ state
    @staticmethod
    def _init_state() -> None:
        defaults = {
            "active_filter": BasketFilter(),
            "filter_form_id": 0,
            "prepared": None,
            "crud_basket_id": "",
            "last_recommendation": None,  # StoredResult | None
            "ai_matrix": None,  # StoredResult | None
            "saved_charts": None,  # StoredResult | None
        }
        for key, value in defaults.items():
            if key not in st.session_state:
                st.session_state[key] = value

    @property
    def version(self) -> int:
        return self.services.repository.data_version()

    @property
    def active_filter(self) -> BasketFilter:
        return st.session_state["active_filter"]

    def _analysis(self, method: str, flt: BasketFilter | None = None, **kwargs: Any) -> pd.DataFrame:
        flt = flt or self.active_filter
        return cached_analysis(
            self.services,
            self.version,
            method,
            (flt.cache_key(), tuple(sorted(kwargs.items()))),
            flt,
            **kwargs,
        )

    def _overview(self, flt: BasketFilter | None = None) -> dict[str, Any]:
        flt = flt or self.active_filter
        return cached_overview(self.services, self.version, flt.cache_key(), flt)

    def _graph(self, flt: BasketFilter | None = None) -> GraphBuildResult:
        flt = flt or self.active_filter
        return cached_graph(self.services, self.version, flt.cache_key(), flt)

    # ------------------------------------------------- versioned session data
    def _store(self, key: str, data: Any, parameters: tuple = ()) -> StoredResult:
        """Save ``data`` in session state, stamped with the current state."""
        stored = StoredResult(
            data,
            self.version,
            self.active_filter.cache_key(),
            tuple(self.active_filter.describe()),
            parameters,
        )
        st.session_state[key] = stored
        return stored

    def _current(self, key: str, what: str) -> StoredResult | None:
        """Return the stored result only if it matches the current data and filters.

        An out-of-date result is removed from the session (so it can never be
        exported by mistake) and the user is told why and how to refresh it.
        """
        stored = st.session_state.get(key)
        if stored is None:
            return None
        if not isinstance(stored, StoredResult):  # defensive: unexpected session content
            st.session_state[key] = None
            return None
        filter_key = self.active_filter.cache_key()
        if stored.matches(self.version, filter_key):
            return stored
        reason = stored.stale_reason(self.version, filter_key)
        st.session_state[key] = None
        st.info(
            f"The previous {what} (created {stored.created_at}) was discarded because {reason} since it was made. "
            "Create it again to get results for the current data."
        )
        return None

    def _run_safely(self, action: str, operation: Callable[[], Any]) -> Any:
        """Run an operation and show a clear English error instead of crashing."""
        try:
            return operation()
        except USER_ERRORS as error:
            self.services.logger.log_warning(action, f"Rejected: {error}")
            st.error(str(error))
        except Exception as error:  # last-resort guard so one page never crashes the app
            self.services.logger.log_error(action, error)
            st.error(f"Unexpected error ({type(error).__name__}): {error}. Details were written to the log.")
        return None

    def _show_figure(self, figure: Any) -> None:
        st.pyplot(figure, clear_figure=False)
        self.services.charts.close(figure)

    @staticmethod
    def _download_csv(label: str, frame: pd.DataFrame, file_name: str, key: str) -> None:
        st.download_button(
            label,
            frame.to_csv(index=False).encode("utf-8"),
            file_name=file_name,
            mime="text/csv",
            key=key,
            disabled=frame.empty,
        )

    # ================================================================= run
    def run(self) -> None:
        st.sidebar.title("Supermarket Basket System")
        page = st.sidebar.radio("Navigate", PAGES, key="page")
        if page in FILTER_PAGES:
            self._sidebar_filters()
        if self.startup_message:
            st.sidebar.caption(self.startup_message)
        if not self.services.repository.is_populated() and page not in (
            "Data Management",
            "System Information",
            "CRUD Operations",
        ):
            if self.services.repository.is_initialised():
                st.warning(
                    "The database is empty: all baskets have been deleted. It is not refilled automatically. "
                    "Open **Data Management** to import a CSV file, or add baskets on **CRUD Operations**."
                )
            else:
                st.warning(
                    "The database has no basket data yet. Open **Data Management** to load and import a CSV file."
                )
            return
        handlers = {
            "Dashboard Overview": self.page_dashboard,
            "Data Management": self.page_data_management,
            "Database and SQL Queries": self.page_database,
            "CRUD Operations": self.page_crud,
            "Basket Analytics": self.page_analytics,
            "Item Relationships and Recommendations": self.page_recommendations,
            "Export and Reports": self.page_export,
            "System Information": self.page_system,
        }
        handlers[page]()

    # ====================================================== shared filters
    def _sidebar_filters(self) -> None:
        """Filter form used by the analysis pages (applied together)."""
        sidebar = st.sidebar
        sidebar.markdown("---")
        sidebar.subheader("Analysis filters")
        form_id = st.session_state["filter_form_id"]
        current = self.active_filter
        first, last = self.services.repository.date_bounds()
        low = parse_iso_date(first) if first else date(2014, 1, 1)
        high = parse_iso_date(last) if last else date.today()
        items = ["(any item)"] + cached_item_names(self.services, self.version, True)
        years = ["(any year)"] + [str(y) for y in cached_years(self.services, self.version)]
        months = ["(any month)"] + [f"{i:02d} - {name}" for i, name in enumerate(MONTH_NAMES, start=1)]

        with sidebar.form(f"filter_form_{form_id}"):
            member_text = st.text_input(
                "Member number", value="" if current.member_id is None else str(current.member_id)
            )
            item_choice = st.selectbox(
                "Item", items, index=items.index(current.item_name) if current.item_name in items else 0
            )
            scope_choice = st.radio(
                "Item filter scope",
                list(ITEM_SCOPES),
                format_func=ITEM_SCOPES.get,
                index=list(ITEM_SCOPES).index(current.item_scope),
                help="Analytics and recommendations always use whole baskets. "
                "'Only the matching item rows' changes the record table/export only.",
            )
            use_day = st.checkbox("Filter by a specific date", value=current.specific_date is not None)
            day = st.date_input(
                "Specific date",
                value=parse_iso_date(current.specific_date) if current.specific_date else low,
                min_value=date(2000, 1, 1),
                max_value=date(2100, 12, 31),
            )
            use_range = st.checkbox(
                "Filter by a date range", value=bool(current.start_date or current.end_date)
            )
            start = st.date_input(
                "Start date",
                value=parse_iso_date(current.start_date) if current.start_date else low,
                min_value=date(2000, 1, 1),
                max_value=date(2100, 12, 31),
            )
            end = st.date_input(
                "End date",
                value=parse_iso_date(current.end_date) if current.end_date else high,
                min_value=date(2000, 1, 1),
                max_value=date(2100, 12, 31),
            )
            month_choice = st.selectbox("Month", months, index=current.month or 0)
            year_choice = st.selectbox(
                "Year",
                years,
                index=years.index(str(current.year)) if current.year and str(current.year) in years else 0,
            )
            min_size = st.number_input(
                "Minimum basket size (0 = no limit)",
                min_value=0,
                max_value=1000,
                value=current.min_basket_size or 0,
                step=1,
            )
            max_size = st.number_input(
                "Maximum basket size (0 = no limit)",
                min_value=0,
                max_value=1000,
                value=current.max_basket_size or 0,
                step=1,
            )
            applied = st.form_submit_button("Apply filters", type="primary")

        if applied:
            candidate = BasketFilter(
                member_id=member_text.strip() or None,
                item_name=None if item_choice == "(any item)" else item_choice,
                item_scope=scope_choice,
                specific_date=day.isoformat() if use_day else None,
                start_date=start.isoformat() if use_range else None,
                end_date=end.isoformat() if use_range else None,
                month=None if month_choice == "(any month)" else int(month_choice[:2]),
                year=None if year_choice == "(any year)" else int(year_choice),
                min_basket_size=int(min_size) or None,
                max_basket_size=int(max_size) or None,
            )
            try:
                st.session_state["active_filter"] = candidate.validated()
                self.services.logger.log_action(
                    "FILTER", "Applied: " + "; ".join(st.session_state["active_filter"].describe())
                )
                st.rerun()
            except ValidationError as error:
                sidebar.error(f"Filter not applied: {error}")
        if sidebar.button("Reset filters"):
            st.session_state["active_filter"] = BasketFilter()
            st.session_state["filter_form_id"] = form_id + 1  # fresh widgets with default values
            self.services.logger.log_action("FILTER", "Filters reset.")
            st.rerun()

    def _scope_banner(self, overview: dict[str, Any]) -> None:
        flt = self.active_filter
        text = "; ".join(flt.describe())
        st.info(
            f"**Current scope:** {text}  \n"
            f"{overview['total_baskets']:,} baskets · {overview['total_observed_records']:,} purchase records · "
            f"{overview['basket_item_rows']:,} basket-item rows · {overview['unique_members']:,} members · "
            f"{overview['unique_items']:,} items"
        )

    def _scope_label(self) -> str:
        return "; ".join(self.active_filter.describe()) if not self.active_filter.is_empty() else ""

    # ============================================================ dashboard
    def page_dashboard(self) -> None:
        st.title("Dashboard Overview")
        overview = self._overview()
        self._scope_banner(overview)
        if overview["total_baskets"] == 0:
            st.warning("No baskets match the current filters. Change or reset the filters in the sidebar.")
            return
        row1 = st.columns(4)
        row1[0].metric(
            "Total observed records", f"{overview['total_observed_records']:,}", help="SUM(observed_count)"
        )
        row1[1].metric("Unique active members", f"{overview['unique_members']:,}")
        row1[2].metric("Unique purchased items", f"{overview['unique_items']:,}")
        row1[3].metric(
            "Total baskets", f"{overview['total_baskets']:,}", help="One basket = one member on one date"
        )
        row2 = st.columns(5)
        row2[0].metric("Average basket size", f"{overview['average_basket_size']:.2f}")
        row2[1].metric("Median basket size", f"{overview['median_basket_size']:.1f}")
        row2[2].metric("Minimum basket size", overview["min_basket_size"])
        row2[3].metric("Maximum basket size", overview["max_basket_size"])
        row2[4].metric(
            "Basket-item rows",
            f"{overview['basket_item_rows']:,}",
            help="COUNT(*) of distinct (basket, item) pairs",
        )
        st.caption(
            f"Date range: {overview['first_date']} to {overview['last_date']}. Basket size = purchase records in a basket."
        )

        last = self.services.repository.last_import()
        mode = self.services.repository.get_metadata("duplicate_mode", "unknown")
        st.caption(
            f"Data status: duplicate mode **{DUPLICATE_MODES.get(mode, mode)}** · data version {self.version}"
            + (f" · last import {last['imported_at']} from {last['source_name']}" if last else "")
        )

        charts = self.services.charts
        scope = self._scope_label()
        left, right = st.columns(2)
        with left:
            self._show_figure(charts.top_items_chart(self._analysis("item_popularity", top_n=10), scope))
        with right:
            self._show_figure(charts.monthly_activity_chart(self._analysis("monthly_activity"), scope))
        left, right = st.columns(2)
        with left:
            self._show_figure(charts.basket_size_chart(self._analysis("basket_size_distribution"), scope))
        with right:
            self._show_figure(charts.top_members_chart(self._analysis("member_activity", top_n=10), scope))

    # ====================================================== data management
    def page_data_management(self) -> None:
        st.title("Data Management")
        services = self.services
        repo = services.repository
        last = repo.last_import()
        counts = services.database.table_counts()
        st.subheader("Current database")
        cols = st.columns(4)
        cols[0].metric("Members", f"{counts['members']:,}")
        cols[1].metric("Items", f"{counts['items']:,}")
        cols[2].metric("Baskets", f"{counts['transactions']:,}")
        cols[3].metric("Basket-item rows", f"{counts['basket_items']:,}")
        if last:
            st.caption(
                f"Last import: {last['imported_at']} · source {last['source_name']} · mode {last['duplicate_mode']}"
            )

        st.subheader("1. Choose a data source and duplicate mode")
        source = st.radio("Data source", ["Default CSV file", "Upload a CSV file"], horizontal=True)
        upload = None
        if source == "Upload a CSV file":
            upload = st.file_uploader(
                "Upload a CSV with columns Member_number, Date, itemDescription", type=["csv"]
            )
        else:
            st.caption(
                f"Default file: `{services.config.display_path(services.config.default_csv)}` (never modified)"
            )
        mode = st.radio(
            "Duplicate handling mode",
            list(DUPLICATE_MODES),
            format_func=DUPLICATE_MODES.get,
            index=list(DUPLICATE_MODES).index(services.config.duplicate_mode),
            horizontal=True,
        )
        with st.expander("What do the duplicate modes mean?"):
            st.markdown(
                "- **Preserve repeated records (default):** every valid row is kept. Rows with the same member, date "
                "and item are stored once with `observed_count` = number of times the row appears. "
                "`observed_count` is how often the record was *observed* in the file, **not** a confirmed quantity.\n"
                "- **Remove exact duplicates:** identical member/date/item rows are dropped after name "
                "standardisation, so every `observed_count` is 1.\n\n"
                "The data has no quantity or receipt number, so it is impossible to know whether a repeated row is "
                "a data-entry duplicate or a real second purchase. Baskets, basket-item pairs and item co-occurrence "
                "are identical in both modes; only purchase-record counts and basket sizes change."
            )

        if st.button("Load and clean data", type="primary"):

            def prepare() -> PreparedDataset:
                if source == "Upload a CSV file":
                    if upload is None:
                        raise DataLoadError("Please choose a CSV file to upload first.")
                    return services.prepare_from_upload(upload.getvalue(), upload.name, mode)
                return services.prepare_from_path(services.config.default_csv, mode)

            prepared = self._run_safely("DATA_LOAD", prepare)
            if prepared is not None:
                st.session_state["prepared"] = prepared
                st.success(f"Loaded and cleaned '{prepared.source_name}'.")

        prepared: PreparedDataset | None = st.session_state.get("prepared")
        if prepared is None:
            st.info(
                "Load and clean a dataset to see the previews, the cleaning report and the import options."
            )
            return

        report = prepared.result.report
        st.subheader(f"2. Review: {prepared.source_name} ({DUPLICATE_MODES[report['duplicate_mode']]})")
        cols = st.columns(4)
        cols[0].metric("Raw records", f"{report['raw_records']:,}")
        cols[1].metric("Retained records", f"{report['retained_records']:,}")
        cols[2].metric("Rejected records", f"{report['rejected_records']:,}")
        cols[3].metric("Exact duplicates found", f"{report['exact_duplicate_records']:,}")
        cols = st.columns(4)
        cols[0].metric("Unique members", f"{report['unique_members']:,}")
        cols[1].metric("Unique items", f"{report['unique_items']:,}")
        cols[2].metric("Baskets", f"{report['unique_baskets']:,}")
        cols[3].metric("Names standardised", f"{report['records_name_standardised']:,}")

        tab_raw, tab_clean, tab_rejected, tab_report = st.tabs(
            ["Raw data", "Cleaned data", "Rejected records", "Cleaning report"]
        )
        with tab_raw:
            st.caption("First 200 rows of the original file, exactly as read.")
            st.dataframe(prepared.raw.head(200))
        with tab_clean:
            st.caption(
                "Row-level cleaned records (ISO dates, standard item names, basket IDs). First 200 rows."
            )
            st.dataframe(prepared.result.valid_records.head(200))
            st.caption("Aggregated basket items as they will be stored in `basket_items` (first 200 rows).")
            st.dataframe(prepared.result.basket_items.head(200))
            self._download_csv(
                "Download cleaned data (CSV)",
                prepared.result.valid_records,
                "cleaned_supermarket_data.csv",
                "dl_clean",
            )
        with tab_rejected:
            if prepared.result.rejected_records.empty:
                st.success("No records were rejected.")
            else:
                st.dataframe(prepared.result.rejected_records)
            self._download_csv(
                "Download rejected records (CSV)",
                prepared.result.rejected_records,
                "rejected_records.csv",
                "dl_rejected",
            )
        with tab_report:
            st.dataframe(prepared.result.report_frame(), hide_index=True)
            comparison = pd.DataFrame(
                [
                    {
                        "mode": DUPLICATE_MODES["preserve"],
                        "retained_records": report["retained_records_if_preserve"],
                        "basket_item_rows": report["basket_item_rows"],
                        "baskets": report["unique_baskets"],
                    },
                    {
                        "mode": DUPLICATE_MODES["remove"],
                        "retained_records": report["retained_records_if_remove"],
                        "basket_item_rows": report["basket_item_rows"],
                        "baskets": report["unique_baskets"],
                    },
                ]
            )
            st.markdown("**Mode comparison**")
            st.dataframe(comparison, hide_index=True)
            st.caption(
                f"Removing duplicates would drop {report['exact_duplicate_records']:,} records. The number of baskets and "
                "basket-item rows does not change, so the co-occurrence graph is the same in both modes."
            )
            self._download_csv(
                "Download cleaning report (CSV)",
                prepared.result.report_frame(),
                "cleaning_report.csv",
                "dl_report",
            )
            if st.button("Save cleaned data, rejected records and report to the exports folder"):

                def save() -> list[str]:
                    exporter = services.exporter
                    paths = [
                        exporter.export_cleaned_data(prepared.result.valid_records),
                        exporter.export_rejected_records(prepared.result.rejected_records),
                    ]
                    paths.extend(exporter.export_cleaning_report(prepared.result.report))
                    return [path.name for path in paths]

                saved = self._run_safely("EXPORT", save)
                if saved:
                    st.success("Saved: " + ", ".join(saved))

        st.subheader("3. Import into the database")
        populated = repo.is_populated()
        current_mode = repo.get_metadata("duplicate_mode")
        if services.is_same_as_last_import(prepared):
            st.info(
                "This exact file was already imported with the same duplicate mode. Importing it again gives the same "
                "result, but it will still replace any CRUD changes made since then."
            )
        if populated and current_mode and current_mode != report["duplicate_mode"]:
            st.warning(
                f"The database currently uses '{DUPLICATE_MODES.get(current_mode, current_mode)}'. "
                f"Importing will switch it to '{DUPLICATE_MODES[report['duplicate_mode']]}'."
            )
        if populated:
            st.warning(
                "Importing **replaces all basket data**, including any changes made on the CRUD page. "
                "A backup copy of the current database is saved in `database/backups` first."
            )
        confirm = st.checkbox("I understand that the current data will be replaced", value=not populated)
        if st.button("Import into database", disabled=not confirm):
            outcome = self._run_safely(
                "DATA_IMPORT", lambda: services.import_prepared(prepared, make_backup=True)
            )
            if outcome:
                summary, backup = outcome
                st.success(
                    f"Imported {summary['observed_records']:,} purchase records into {summary['transactions']:,} baskets "
                    f"({summary['basket_items']:,} basket-item rows)."
                    + (f" Backup: {backup.name}" if backup else "")
                )

    # ============================================================ database
    def page_database(self) -> None:
        st.title("Database and SQL Queries")
        tab_search, tab_library, tab_custom, tab_schema = st.tabs(
            ["Browse and search", "Predefined SQL queries", "Custom read-only SQL", "Schema and integrity"]
        )
        with tab_search:
            self._database_search()
        with tab_library:
            self._database_library()
        with tab_custom:
            self._database_custom()
        with tab_schema:
            self._database_schema()

    def _database_search(self) -> None:
        repo = self.services.repository
        st.caption(
            "Search the stored records. All values are sent to SQLite as parameters, never pasted into SQL text."
        )
        with st.form("db_search"):
            c1, c2, c3 = st.columns(3)
            member = c1.text_input("Member number")
            basket_id = c2.text_input("Basket ID (e.g. B1808-20150721)")
            item = c3.selectbox(
                "Item", ["(any item)"] + cached_item_names(self.services, self.version, False)
            )
            c1, c2, c3 = st.columns(3)
            use_day = c1.checkbox("Specific date")
            day = c1.date_input("Date", value=date(2015, 1, 1), key="db_day")
            use_range = c2.checkbox("Date range")
            start = c2.date_input("From", value=date(2014, 1, 1), key="db_start")
            end = c3.date_input("To", value=date(2015, 12, 31), key="db_end")
            c1, c2, c3 = st.columns(3)
            min_size = c1.number_input("Min basket size (0 = any)", 0, 1000, 0)
            max_size = c2.number_input("Max basket size (0 = any)", 0, 1000, 0)
            scope = c3.radio("Item rows shown", [FULL_BASKET, MATCHING_ITEMS], format_func=ITEM_SCOPES.get)
            submitted = st.form_submit_button("Search", type="primary")
        keyword = st.text_input(
            "Find item names containing", help="Case-insensitive; % and _ are treated as normal characters."
        )
        if keyword:
            found = self._run_safely("DB_QUERY", lambda: repo.search_item_names(keyword))
            if found is not None:
                st.dataframe(found, hide_index=True)
        if not submitted:
            return

        def run_search() -> pd.DataFrame:
            if basket_id.strip():
                header, items = repo.get_basket(basket_id)
                frame = items.assign(
                    basket_id=header["transaction_id"],
                    member_id=header["member_id"],
                    transaction_date=header["transaction_date"],
                )
                return frame[["basket_id", "member_id", "transaction_date", "item_name", "observed_count"]]
            flt = BasketFilter(
                member_id=member.strip() or None,
                item_name=None if item == "(any item)" else item,
                item_scope=scope,
                specific_date=day.isoformat() if use_day else None,
                start_date=start.isoformat() if use_range else None,
                end_date=end.isoformat() if use_range else None,
                min_basket_size=int(min_size) or None,
                max_basket_size=int(max_size) or None,
            ).validated()
            st.caption("Conditions: " + "; ".join(flt.describe()))
            return repo.search_records(flt)

        result = self._run_safely("DB_QUERY", run_search)
        if result is None:
            return
        if result.empty:
            st.warning("No records match these conditions.")
            return
        baskets = result["basket_id"].nunique()
        st.success(f"{len(result):,} rows from {baskets:,} baskets. Showing up to 1,000 rows.")
        st.dataframe(result.head(1000), hide_index=True)
        self._download_csv("Download search results (CSV)", result, "search_results.csv", "dl_search")

    def _database_library(self) -> None:
        queries = self._run_safely(
            "DB_QUERY",
            lambda: self.services.database.load_named_queries(self.services.config.example_queries_path),
        )
        if not queries:
            return
        read_only = [query for query in queries if query["read_only"]]
        names = [query["name"] for query in read_only]
        choice = st.selectbox("Choose a query", names)
        query = read_only[names.index(choice)]
        st.caption(query["description"])
        st.code(query["sql"], language="sql")
        if st.button("Run selected query", type="primary"):
            frame = self._run_safely(
                "DB_QUERY",
                lambda: self.services.database.run_read_only_query(
                    query["sql"], self.services.config.sql_result_row_limit
                ),
            )
            if frame is not None:
                self.services.logger.log_action(
                    "DB_QUERY", f"Ran predefined query '{query['name']}' ({len(frame)} rows)."
                )
                st.dataframe(frame, hide_index=True)
                st.caption(f"{len(frame)} rows (limit {self.services.config.sql_result_row_limit}).")

    def _database_custom(self) -> None:
        st.caption(
            "Write one SELECT (or WITH ... SELECT) statement. It runs on a **read-only** connection: "
            "statements that would change data are refused."
        )
        sql = st.text_area(
            "SQL query", value="SELECT item_name FROM items ORDER BY item_name LIMIT 10;", height=150
        )
        if st.button("Run read-only query"):
            frame = self._run_safely(
                "DB_QUERY",
                lambda: self.services.database.run_read_only_query(
                    sql, self.services.config.sql_result_row_limit
                ),
            )
            if frame is not None:
                self.services.logger.log_action(
                    "DB_QUERY", f"Ran custom read-only query ({len(frame)} rows)."
                )
                st.dataframe(frame, hide_index=True)

    def _database_schema(self) -> None:
        database = self.services.database
        counts = database.table_counts()
        st.dataframe(pd.DataFrame({"table": list(counts), "rows": list(counts.values())}), hide_index=True)
        st.write("Indexes:", ", ".join(database.list_indexes()))
        report = database.integrity_report()
        st.write(
            f"Integrity check: **{report['integrity_check']}** · foreign-key violations: "
            f"**{report['foreign_key_violations']}** · foreign keys enforced: **{report['foreign_keys_enabled']}**"
        )
        st.code(self.services.config.schema_path.read_text(encoding="utf-8"), language="sql")

    # ================================================================= CRUD
    def page_crud(self) -> None:
        st.title("CRUD Operations")
        st.caption(
            "Changes are saved to the SQLite database immediately and all statistics, charts and recommendations update."
        )
        tab_add, tab_view, tab_update, tab_delete = st.tabs(
            ["Add Record", "View Record", "Update Record", "Delete Record"]
        )
        with tab_add:
            self._crud_add()
        with tab_view:
            self._crud_view()
        with tab_update:
            self._crud_update()
        with tab_delete:
            self._crud_delete()

    def _item_options(self) -> list[str]:
        return cached_item_names(self.services, self.version, False)

    def _crud_add(self) -> None:
        repo = self.services.repository
        left, right = st.columns(2)
        with left.form("add_member", clear_on_submit=True):
            st.markdown("**Create a member**")
            member = st.text_input("New member number")
            if st.form_submit_button("Create member"):
                created = self._run_safely("CRUD_CREATE", lambda: repo.add_member(member))
                if created is not None:
                    st.success(f"Member {created} created.")
        with right.form("add_item", clear_on_submit=True):
            st.markdown("**Add a new catalogue item**")
            name = st.text_input("New item name")
            if st.form_submit_button("Add item"):
                item_id = self._run_safely("CRUD_CREATE", lambda: repo.add_item(name))
                if item_id is not None:
                    st.success(f"Item added with item_id {item_id}.")

        with st.form("create_basket"):
            st.markdown("**Create a basket for a member (with its first item)**")
            c1, c2, c3, c4 = st.columns(4)
            member = c1.text_input("Member number", key="cb_member")
            day = c2.date_input("Basket date", value=date(2015, 12, 31), key="cb_date")
            item = c3.selectbox("Item", self._item_options(), key="cb_item")
            count = c4.number_input(
                "Observed count", min_value=1, max_value=1000, value=1, step=1, key="cb_count"
            )
            create_member = st.checkbox("Create the member if it does not exist", key="cb_create_member")
            if st.form_submit_button("Create basket", type="primary"):
                basket = self._run_safely(
                    "CRUD_CREATE",
                    lambda: repo.create_basket(member, day, item, int(count), create_member=create_member),
                )
                if basket:
                    st.session_state["crud_basket_id"] = basket
                    st.success(f"Basket {basket} created.")

        with st.form("add_to_basket"):
            st.markdown("**Add an item to an existing basket**")
            c1, c2, c3 = st.columns(3)
            basket_id = c1.text_input("Basket ID", value=st.session_state["crud_basket_id"], key="ab_basket")
            item = c2.selectbox("Item", self._item_options(), key="ab_item")
            count = c3.text_input("Observed count (whole number ≥ 1)", value="1", key="ab_count")
            if st.form_submit_button("Add item to basket", type="primary"):
                done = self._run_safely(
                    "CRUD_CREATE", lambda: repo.add_item_to_basket(basket_id, item, count) or True
                )
                if done:
                    st.success(f"Added '{item}' to {basket_id.strip()}.")

    def _basket_preview(
        self, basket_id: str, action: str = "CRUD_READ"
    ) -> tuple[dict[str, Any], pd.DataFrame] | None:
        if not basket_id.strip():
            return None
        result = self._run_safely(action, lambda: self.services.repository.get_basket(basket_id))
        if result:
            header, items = result
            st.markdown(
                f"**{header['transaction_id']}** · member {header['member_id']} · {header['transaction_date']} · "
                f"{header['distinct_items']} distinct items · basket size {header['basket_size']}"
            )
            st.dataframe(items, hide_index=True)
        return result

    def _crud_view(self) -> None:
        repo = self.services.repository
        basket_id = st.text_input(
            "Basket ID to view", value=st.session_state["crud_basket_id"], key="view_basket"
        )
        if basket_id.strip():
            self._basket_preview(basket_id)
        member = st.text_input("Or list all baskets of member", key="view_member")
        if member.strip():
            baskets = self._run_safely(
                "CRUD_READ", lambda: repo.search_baskets(BasketFilter(member_id=member).validated())
            )
            if baskets is not None:
                if baskets.empty:
                    st.warning("This member has no baskets.")
                else:
                    st.dataframe(baskets, hide_index=True)

    def _crud_update(self) -> None:
        repo = self.services.repository
        basket_id = st.text_input(
            "Basket ID to update", value=st.session_state["crud_basket_id"], key="upd_basket"
        )
        loaded = self._basket_preview(basket_id) if basket_id.strip() else None
        if not loaded:
            st.info("Enter an existing basket ID (see View Record or Database search).")
            return
        header, items = loaded
        basket_id = header["transaction_id"]
        item_names = list(items["item_name"])

        with st.form("upd_count"):
            st.markdown("**Change an observed count**")
            c1, c2 = st.columns(2)
            item = c1.selectbox("Item in this basket", item_names, key="uc_item")
            count = c2.text_input("New observed count", value="1", key="uc_count")
            if st.form_submit_button("Update count", type="primary"):
                if self._run_safely(
                    "CRUD_UPDATE", lambda: repo.update_observed_count(basket_id, item, count) or True
                ):
                    st.success(f"Updated '{item}' in {basket_id}.")
                    st.rerun()

        with st.form("upd_replace"):
            st.markdown(
                "**Replace an item in this basket only** (other baskets and the item catalogue are not changed)"
            )
            c1, c2 = st.columns(2)
            old_item = c1.selectbox("Current item", item_names, key="ur_old")
            new_item = c2.selectbox("Replace with", self._item_options(), key="ur_new")
            merge = st.checkbox("If the new item is already in the basket, merge the counts", key="ur_merge")
            if st.form_submit_button("Replace item", type="primary"):
                if self._run_safely(
                    "CRUD_UPDATE",
                    lambda: repo.replace_basket_item(basket_id, old_item, new_item, merge) or True,
                ):
                    st.success(f"Replaced '{old_item}' with '{new_item}' in {basket_id}.")
                    st.rerun()

        with st.form("upd_move"):
            st.markdown("**Change the basket's member or date** (the basket ID changes with them)")
            c1, c2 = st.columns(2)
            member = c1.text_input("Member number", value=str(header["member_id"]), key="um_member")
            day = c2.date_input("Date", value=parse_iso_date(header["transaction_date"]), key="um_date")
            create_member = st.checkbox("Create the member if it does not exist", key="um_create")
            merge = st.checkbox(
                "If a basket already exists for that member and date, merge into it", key="um_merge"
            )
            if st.form_submit_button("Update member/date", type="primary"):
                new_id = self._run_safely(
                    "CRUD_UPDATE",
                    lambda: repo.move_basket(
                        basket_id, member, day, merge_if_conflict=merge, create_member=create_member
                    ),
                )
                if new_id:
                    st.session_state["crud_basket_id"] = new_id
                    st.success(f"Basket is now {new_id}.")
                    st.rerun()

    def _crud_delete(self) -> None:
        repo = self.services.repository
        basket_id = st.text_input(
            "Basket ID to delete from", value=st.session_state["crud_basket_id"], key="del_basket"
        )
        loaded = self._basket_preview(basket_id) if basket_id.strip() else None
        if not loaded:
            st.info("Enter an existing basket ID to see what can be deleted.")
            return
        header, items = loaded
        basket_id = header["transaction_id"]

        st.markdown("**Delete one item from this basket**")
        item = st.selectbox("Item to delete", list(items["item_name"]), key="di_item")
        if len(items) == 1:
            st.warning(
                "This is the basket's only item: deleting it will also delete the basket, so no empty basket remains."
            )
        else:
            st.caption(f"Will delete: {basket_id} → '{item}'.")
        confirm_item = st.checkbox(f"Yes, delete '{item}' from {basket_id}", key="di_confirm")
        if st.button("Delete item", disabled=not confirm_item):
            result = self._run_safely("CRUD_DELETE", lambda: repo.delete_basket_item(basket_id, item))
            if result:
                st.success(
                    f"Deleted '{item}'."
                    + (" The empty basket was removed." if result["basket_deleted"] else "")
                )
                st.rerun()

        st.markdown("---")
        st.markdown(
            f"**Delete the whole basket {basket_id}** ({len(items)} item rows shown above will be removed)"
        )
        confirm_basket = st.checkbox(f"Yes, permanently delete basket {basket_id}", key="db_confirm")
        if st.button("Delete basket", type="primary", disabled=not confirm_basket):
            removed = self._run_safely("CRUD_DELETE", lambda: repo.delete_basket(basket_id))
            if removed is not None:
                st.session_state["crud_basket_id"] = ""
                st.success(f"Deleted basket {basket_id} and its {removed} item rows.")
                st.rerun()

    # ============================================================ analytics
    def page_analytics(self) -> None:
        st.title("Basket Analytics")
        overview = self._overview()
        self._scope_banner(overview)
        if overview["total_baskets"] == 0:
            st.warning("No baskets match the current filters. Change or reset the filters in the sidebar.")
            return
        charts = self.services.charts
        scope = self._scope_label()
        tabs = st.tabs(
            ["Items", "Members", "Time trends", "Basket size", "Repeat purchases", "Filtered records"]
        )

        with tabs[0]:
            top_n = st.selectbox("Number of items", [5, 10, 20, 50], index=1, key="an_items_n")
            popular = self._analysis("item_popularity", top_n=top_n)
            least = self._analysis("item_popularity", top_n=top_n, least=True)
            self._show_figure(charts.top_items_chart(popular, scope, top_n))
            left, right = st.columns(2)
            left.markdown(f"**Top {top_n} most frequently purchased items**")
            left.dataframe(popular, hide_index=True)
            right.markdown(f"**{top_n} least frequently purchased items**")
            right.dataframe(least, hide_index=True)
            st.caption(
                "purchase_records = SUM(observed_count); baskets_containing = number of different baskets with the item; "
                "basket_percentage = share of baskets in scope. Ties are ordered by item name."
            )
            all_items = self._analysis("item_popularity", top_n=None)
            self._download_csv(
                "Download item popularity (all items)", all_items, "item_popularity.csv", "dl_items"
            )

        with tabs[1]:
            top_n = st.selectbox("Number of members", [5, 10, 20, 50], index=1, key="an_members_n")
            sort_by = st.radio(
                "Rank members by",
                ["baskets", "purchase_records"],
                horizontal=True,
                format_func=lambda v: "Number of baskets" if v == "baskets" else "Number of purchase records",
            )
            members = self._analysis("member_activity", top_n=top_n, sort_by=sort_by)
            self._show_figure(charts.top_members_chart(self._analysis("member_activity", top_n=10), scope))
            st.dataframe(members, hide_index=True)
            st.caption("baskets = shopping days; purchase_records = item records across those baskets.")

        with tabs[2]:
            monthly = self._analysis("monthly_activity")
            self._show_figure(charts.monthly_activity_chart(monthly, scope))
            left, right = st.columns(2)
            left.markdown("**Monthly activity**")
            left.dataframe(monthly, hide_index=True)
            right.markdown("**Yearly comparison**")
            right.dataframe(self._analysis("yearly_comparison"), hide_index=True)
            daily = self._analysis("daily_activity")
            st.markdown(
                "**Daily activity** (days without baskets in the scope are listed with 0 and has_records = False)"
            )
            st.line_chart(daily.set_index("date")[["baskets", "purchase_records"]])
            st.dataframe(daily, hide_index=True, height=250)
            items = cached_item_names(self.services, self.version, True)
            default = items.index("whole milk") if "whole milk" in items else 0
            chosen = st.selectbox("Monthly trend for item", items, index=default)
            trend = self._analysis("item_monthly_trend", item_name=chosen)
            self._show_figure(charts.item_trend_chart(trend, chosen, scope))
            st.dataframe(trend, hide_index=True)

        with tabs[3]:
            measure = st.radio(
                "Measure",
                ["basket_size", "distinct_items"],
                horizontal=True,
                format_func=lambda v: (
                    "Purchase records per basket" if v == "basket_size" else "Distinct items per basket"
                ),
            )
            distribution = self._analysis("basket_size_distribution", by=measure)
            self._show_figure(charts.basket_size_chart(distribution, scope))
            st.dataframe(distribution, hide_index=True)
            c = st.columns(4)
            c[0].metric("Average", f"{overview['average_basket_size']:.2f}")
            c[1].metric("Median", f"{overview['median_basket_size']:.1f}")
            c[2].metric("Minimum", overview["min_basket_size"])
            c[3].metric("Maximum", overview["max_basket_size"])
            st.markdown("**Largest baskets and their items**")
            st.dataframe(self._analysis("largest_baskets", top_n=5), hide_index=True)

        with tabs[4]:
            summary = self.services.analytics.repeat_purchase_summary(self.active_filter)
            c = st.columns(4)
            c[0].metric(
                "Returning members (≥2 baskets)",
                f"{summary['returning_members']:,}",
                f"{summary['returning_member_percentage']}%",
                delta_color="off",
            )
            c[1].metric("Average baskets per member", summary["average_baskets_per_member"])
            c[2].metric(
                "Member-item pairs bought on ≥2 dates",
                f"{summary['repeated_member_item_pairs']:,}",
                f"{summary['repeat_pair_percentage']}%",
                delta_color="off",
            )
            c[3].metric("Members with a repeated item", f"{summary['members_with_repeat_item']:,}")
            min_dates = st.slider("Minimum number of different dates", 2, 6, 2)
            st.markdown("**Members buying the same item on several dates**")
            st.dataframe(self._analysis("repeat_purchases", min_dates=min_dates, top_n=50), hide_index=True)
            st.markdown("**Repeat buyers per item**")
            st.dataframe(self._analysis("repeat_purchase_by_item", top_n=30), hide_index=True)

        with tabs[5]:
            records = self._run_safely(
                "FILTER", lambda: self.services.repository.search_records(self.active_filter)
            )
            if records is not None:
                scope_text = (
                    ITEM_SCOPES[self.active_filter.item_scope]
                    if self.active_filter.item_name
                    else "All items of the selected baskets"
                )
                st.caption(
                    f"Rows shown: {scope_text}. {len(records):,} rows from {records['basket_id'].nunique():,} baskets."
                )
                if records.empty:
                    st.warning("No records match the current filters.")
                st.dataframe(records.head(2000), hide_index=True)
                self._download_csv(
                    "Download filtered records (CSV)", records, "filtered_records.csv", "dl_filtered"
                )

    # ====================================================== recommendations
    def page_recommendations(self) -> None:
        st.title("Item Relationships and Recommendations")
        overview = self._overview()
        self._scope_banner(overview)
        if overview["total_baskets"] == 0:
            st.warning("No baskets match the current filters.")
            return
        build = self._graph()
        graph = build.graph
        summary = self.services.algorithms.graph_summary(graph)
        c = st.columns(5)
        c[0].metric("Item nodes", summary["nodes"])
        c[1].metric("Co-occurrence edges", f"{summary['edges']:,}")
        c[2].metric("Isolated items", summary["isolated_nodes"])
        c[3].metric("Baskets used (N)", f"{summary['total_baskets']:,}")
        c[4].metric(
            "Build time",
            f"{(build.load_seconds + build.build_seconds) * 1000:.1f} ms",
            help=f"SQL load {build.load_seconds * 1000:.1f} ms + graph build {build.build_seconds * 1000:.1f} ms "
            f"({build.pair_operations:,} pair updates). Measured on this computer; cached until the data or filters change.",
        )

        st.subheader("Customers whose baskets contained this item also bought...")
        items = sorted(graph.nodes)
        default = items.index("whole milk") if "whole milk" in items else 0
        with st.form("recommend"):
            c1, c2, c3, c4 = st.columns(4)
            item = c1.selectbox("Selected item", items, index=default)
            top_k = c2.slider("Top-K", 1, 30, self.services.config.default_top_k)
            sort_by = c3.selectbox("Rank by", list(SORT_OPTIONS), format_func=SORT_OPTIONS.get)
            min_count = c4.number_input(
                "Minimum co-occurrence", 1, 1000, max(self.services.config.min_cooccurrence, 1)
            )
            st.form_submit_button("Recommend", type="primary")
        result = self._run_safely(
            "ALGORITHM",
            lambda: self.services.algorithms.recommend(graph, item, top_k, sort_by, int(min_count)),
        )
        if result is None:
            st.session_state["last_recommendation"] = None
        else:
            parameters = (result.selected_item, sort_by, int(top_k), int(min_count))
            self._store("last_recommendation", result.table, parameters)
            if result.message:
                st.info(result.message)
            st.dataframe(result.table, hide_index=True)
            st.caption(
                f"{result.neighbour_count} items share at least one basket with '{result.selected_item}'. "
                f"Recommendation time: {result.seconds * 1000:.3f} ms. "
                "Support = baskets with both / N · Confidence = baskets with both / baskets with the selected item · "
                "Lift = confidence / share of baskets with the related item (lift > 1: bought together more often than expected by chance)."
            )
            st.warning(
                "This is an association method based on historical basket co-occurrence. It is not a trained machine-learning "
                "model and does not show that one item causes the purchase of another. Use a minimum co-occurrence to avoid "
                "misleadingly high lift values from rare items."
            )
            self._download_csv(
                "Download recommendations (CSV)", result.table, "recommendations.csv", "dl_rec"
            )
            if result.table.empty:
                st.info("No network is drawn because the recommendation table above is empty.")
            else:
                subgraph = self.services.algorithms.recommendation_subgraph(
                    graph, result.selected_item, result.table
                )
                self._show_figure(
                    self.services.charts.network_chart(
                        subgraph,
                        f"Recommendation Network: {result.selected_item} and the {len(result.table)} Items in the Table",
                        result.selected_item,
                        self._scope_label(),
                        note=recommendation_note(sort_by, int(top_k), int(min_count)),
                    )
                )
                st.caption(
                    "The network shows exactly the related items listed in the table above (same ranking, Top-K "
                    "and minimum co-occurrence). Edge width and labels always show the co-occurrence count, "
                    "even when the items were ranked by confidence or lift."
                )

        st.subheader("Most common item combinations")
        top_n = st.selectbox("Number of pairs", [5, 10, 20, 50], index=1, key="pairs_n")
        pairs = self.services.algorithms.top_pairs(graph, top_n)
        self._show_figure(self.services.charts.item_pairs_chart(pairs, self._scope_label(), top_n))
        st.dataframe(pairs, hide_index=True)
        st.caption(
            "A pair is counted once per basket, (A, B) and (B, A) are the same pair, and an item is never paired with itself."
        )
        with st.expander("Global network of the strongest relationships (independent of the table above)"):
            max_edges = st.slider("Number of strongest edges", 5, 40, 20)
            strong = self.services.algorithms.strongest_subgraph(graph, max_edges)
            self._show_figure(
                self.services.charts.network_chart(
                    strong,
                    f"Global Network: the {strong.number_of_edges()} Strongest Co-occurrence Pairs",
                    None,
                    self._scope_label(),
                    note="Global view of all items in scope; not related to the recommendation settings above.",
                )
            )
        with st.expander("How the algorithm works and its complexity"):
            st.markdown(ALGORITHM_EXPLANATION)
            if st.button("Run timing benchmark (all stored baskets)"):
                st.dataframe(self.services.algorithms.benchmark(), hide_index=True)
                st.caption(
                    "Times are measured on this computer and vary between runs; Big-O describes growth, not seconds."
                )

    # =============================================================== export
    def page_export(self) -> None:
        st.title("Export and Reports")
        services = self.services
        flt = self.active_filter
        overview = self._overview()
        self._scope_banner(overview)
        st.caption(
            f"Files are saved in `{services.config.exports_dir.name}/` and charts in `{services.config.charts_dir.name}/`. "
            "Each file name has a timestamp so nothing is overwritten."
        )

        st.subheader("Data exports")
        c1, c2 = st.columns(2)
        if c1.button("Export all current database records (CSV)"):
            records = self._run_safely("EXPORT", lambda: services.repository.search_records(BasketFilter()))
            if records is not None:
                path = self._run_safely(
                    "EXPORT", lambda: services.exporter.export_dataframe(records, "database_basket_items")
                )
                if path:
                    st.success(f"Saved {len(records):,} rows to {path.name}")
        if c2.button("Export filtered records (CSV)"):
            records = self._run_safely("EXPORT", lambda: services.repository.search_records(flt))
            if records is not None:
                if records.empty:
                    st.warning("No records match the current filters; nothing was exported.")
                else:
                    path = self._run_safely(
                        "EXPORT", lambda: services.exporter.export_dataframe(records, "filtered_records")
                    )
                    if path:
                        st.success(f"Saved {len(records):,} rows to {path.name}")
        prepared: PreparedDataset | None = st.session_state.get("prepared")
        if prepared is not None:
            if st.button("Export cleaned dataset and cleaning report from Data Management"):

                def save() -> list[str]:
                    paths = [
                        services.exporter.export_cleaned_data(prepared.result.valid_records),
                        services.exporter.export_rejected_records(prepared.result.rejected_records),
                    ]
                    paths.extend(services.exporter.export_cleaning_report(prepared.result.report))
                    return [p.name for p in paths]

                saved = self._run_safely("EXPORT", save)
                if saved:
                    st.success("Saved: " + ", ".join(saved))
        else:
            st.caption(
                "To export the cleaned CSV and cleaning report, first run 'Load and clean data' on Data Management."
            )

        st.subheader("Analytical report")
        tables = self._report_tables()
        c1, c2 = st.columns(2)
        if c1.button("Save analytical report to exports folder"):
            folder = self._run_safely("EXPORT", lambda: services.exporter.export_report_bundle(tables))
            if folder:
                st.success(f"Saved {len(tables)} CSV files in {folder.name}/")
        c2.download_button(
            "Download analytical report (ZIP of CSV files)",
            services.exporter.zip_bytes(tables),
            file_name="analytics_report.zip",
            mime="application/zip",
        )
        st.caption("Includes: " + ", ".join(tables))

        st.subheader("Charts (PNG, 300 DPI)")
        if st.button("Generate and save all six charts"):
            saved = self._run_safely("CHART", self._save_all_charts)
            if saved:
                self._store("saved_charts", saved)
                st.success("Saved: " + ", ".join(path.name for path in saved))
        charts_state = self._current("saved_charts", "set of saved charts")
        for path in charts_state.data if charts_state else []:
            if path.exists():
                st.download_button(
                    f"Download {path.name}",
                    path.read_bytes(),
                    file_name=path.name,
                    mime="image/png",
                    key=f"dl_{path.name}",
                )

        st.subheader("AI-ready basket-item binary matrix")
        st.caption(
            "Rows = baskets (basket_id is an identifier, not a feature), columns = items, 1 = item in basket, 0 = not. "
            "Suitable for association-rule mining, market basket analysis and recommender systems."
        )
        if st.button("Build binary matrix for the current scope"):
            matrix = self._run_safely("ALGORITHM", lambda: services.algorithms.binary_matrix(flt))
            if matrix is not None:
                self._store("ai_matrix", matrix)
        matrix_state = self._current("ai_matrix", "binary matrix")
        matrix = matrix_state.data if matrix_state else None
        if matrix is not None:
            st.write(
                f"Matrix shape: {matrix.shape[0]:,} baskets × {matrix.shape[1]} items; total 1s = {int(matrix.values.sum()):,}"
            )
            st.dataframe(matrix.head(20))
            c1, c2 = st.columns(2)
            if c1.button("Save matrix to exports folder"):
                path = self._run_safely(
                    "EXPORT",
                    lambda: services.exporter.export_dataframe(matrix, "ai_ready_basket_matrix", index=True),
                )
                if path:
                    st.success(f"Saved {path.name}")
            c2.download_button(
                "Download matrix (CSV)",
                matrix.to_csv().encode("utf-8"),
                file_name="ai_ready_basket_matrix.csv",
                mime="text/csv",
            )

        st.subheader("Recommendation results")
        stored = self._current("last_recommendation", "recommendation result")
        recommendation = stored.data if stored else None
        if recommendation is None or recommendation.empty:
            st.caption("Run a recommendation on the 'Item Relationships and Recommendations' page first.")
        else:
            item, sort_by, top_k, min_count = stored.parameters
            st.caption(
                f"Settings: selected item '{item}', ranked by {SORT_OPTIONS[sort_by].lower()}, Top-{top_k}, "
                f"minimum co-occurrence {min_count}; data version {stored.data_version}; created {stored.created_at}."
            )
            st.dataframe(recommendation, hide_index=True)
            if st.button("Save recommendation results to exports folder"):
                path = self._run_safely(
                    "EXPORT", lambda: services.exporter.export_dataframe(recommendation, "recommendations")
                )
                if path:
                    st.success(f"Saved {path.name}")

    def _report_tables(self) -> dict[str, pd.DataFrame]:
        graph = self._graph().graph
        overview = self._overview()
        filters = pd.DataFrame({"filter": self.active_filter.describe()})
        tables = {
            "filters_applied": filters,
            "overview_statistics": self.services.exporter.overview_frame(overview),
            "item_popularity": self._analysis("item_popularity", top_n=None),
            "member_activity": self._analysis("member_activity", top_n=None),
            "monthly_trends": self._analysis("monthly_activity"),
            "yearly_comparison": self._analysis("yearly_comparison"),
            "basket_size_distribution": self._analysis("basket_size_distribution"),
            "item_combinations": self.services.algorithms.top_pairs(graph, max(1, graph.number_of_edges())),
            "repeat_purchases_by_item": self._analysis("repeat_purchase_by_item", top_n=None),
        }
        # Only a recommendation made from the current data and filters is included.
        stored = st.session_state.get("last_recommendation")
        if (
            isinstance(stored, StoredResult)
            and stored.matches(self.version, self.active_filter.cache_key())
            and not stored.data.empty
        ):
            item, sort_by, top_k, min_count = stored.parameters
            tables["recommendation_results"] = stored.data
            tables["recommendation_settings"] = pd.DataFrame(
                {
                    "setting": ["selected_item", "rank_by", "top_k", "min_cooccurrence", "data_version"],
                    "value": [item, sort_by, str(top_k), str(min_count), str(stored.data_version)],
                }
            )
        return tables

    def _save_all_charts(self) -> list:
        charts = self.services.charts
        scope = self._scope_label()
        graph = self._graph().graph
        figures = {
            "01_top_items.png": charts.top_items_chart(self._analysis("item_popularity", top_n=10), scope),
            "02_monthly_basket_activity.png": charts.monthly_activity_chart(
                self._analysis("monthly_activity"), scope
            ),
            "03_top_members.png": charts.top_members_chart(
                self._analysis("member_activity", top_n=10), scope
            ),
            "04_basket_size_distribution.png": charts.basket_size_chart(
                self._analysis("basket_size_distribution"), scope
            ),
            "05_item_combinations.png": charts.item_pairs_chart(
                self.services.algorithms.top_pairs(graph, 10), scope
            ),
        }
        if graph.number_of_nodes():
            focus = (
                "whole milk"
                if graph.has_node("whole milk")
                else max(graph.nodes, key=lambda n: graph.nodes[n]["basket_count"])
            )
            top_k = self.services.config.network_top_k
            min_count = max(self.services.config.min_cooccurrence, 1)
            table = self.services.algorithms.recommend(graph, focus, top_k, "cooccurrence", min_count).table
            if not table.empty:
                subgraph = self.services.algorithms.recommendation_subgraph(graph, focus, table)
                figures["06_cooccurrence_network.png"] = charts.network_chart(
                    subgraph,
                    f"Co-occurrence Network: {focus} and its Top-{len(table)} Related Items",
                    focus,
                    scope,
                    note=recommendation_note("cooccurrence", top_k, min_count),
                )
        # A timestamp keeps charts saved from the interface separate from the
        # charts written by tools/generate_evidence.py (same base names), so
        # neither overwrites the other.
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        return [
            charts.save(figure, f"{Path(name).stem}_{stamp}{Path(name).suffix}")
            for name, figure in figures.items()
        ]

    # =============================================================== system
    def page_system(self) -> None:
        st.title("System Information")
        services = self.services
        config = services.config
        st.subheader("Database status")
        exists = services.database.database_exists()
        st.write(f"Database file: `{config.display_path(config.database_path)}` · exists: **{exists}**")
        if exists:
            counts = services.database.table_counts()
            st.dataframe(
                pd.DataFrame({"table": list(counts), "rows": list(counts.values())}), hide_index=True
            )
            st.write(services.database.integrity_report())
            mode = services.repository.get_metadata("duplicate_mode", "unknown")
            st.write(
                f"Current duplicate strategy: **{DUPLICATE_MODES.get(mode, mode)}** · data version {self.version}"
            )
        st.subheader("How to use the system")
        st.markdown(USAGE_TEXT)
        st.subheader("Dataset limitations")
        st.markdown(LIMITATIONS_TEXT)
        st.subheader("Algorithm summary")
        st.markdown(ALGORITHM_EXPLANATION)
        st.subheader("Configuration")
        st.json({key: str(value) for key, value in vars(config).items()})
        st.subheader("Recent activity log")
        st.code("\n".join(services.logger.read_recent(40)) or "(log is empty)", language="text")


USAGE_TEXT = """
1. **Data Management** – load the default CSV or upload one, choose the duplicate mode, review the cleaning report,
   then import (the current data is backed up first).
2. **Dashboard Overview** – key figures and four charts for the current filter scope.
3. **Basket Analytics** – items, members, time trends, basket sizes, repeat purchases and the filtered record table.
4. **Item Relationships and Recommendations** – related items with support, confidence and lift, item pairs and networks.
5. **Database and SQL Queries** – search records, run predefined read-only SQL, or write your own SELECT query.
6. **CRUD Operations** – add, view, update and delete members, items and baskets (with confirmation for deletes).
7. **Export and Reports** – CSV exports, the analytical report, 300-DPI charts, the AI-ready matrix and recommendations.

Filters in the sidebar apply together to the Dashboard, Analytics, Recommendations and Export pages. Use **Reset filters** to clear them.
"""

LIMITATIONS_TEXT = """
- The data contains only a member number, a date and an item name. There is **no price, revenue, profit, quantity,
  store, customer demographic, payment method, time of day or receipt number**, so none of these are analysed.
- A basket is *all items of one member on one date*. A member may have shopped more than once that day; the data
  cannot tell these trips apart, so a basket is an analysis unit, not a verified receipt.
- `observed_count` counts how often a (member, date, item) row appears in the file. It is not a confirmed purchase
  quantity; repeated rows may be data-entry duplicates.
- Purchase-record counts are not sales revenue. Co-occurrence and lift describe association, not causation.
- Every stored `observed_count` is limited to 1–1000 (also after merging rows); member numbers must be between 1 and
  9,223,372,036,854,775,807.
"""

ALGORITHM_EXPLANATION = """
**Weighted, undirected item co-occurrence graph.** Each item is a node; an edge joins two items that appear in the same
basket; the edge weight is the number of *different* baskets containing both.

**Construction.** Read the scoped basket-item rows with SQL → group them by basket into Python `set`s (so repeated items
count once) → for each basket, `itertools.combinations(sorted(items), 2)` yields each unordered pair once with no
self-pairs → create the edge with weight 1 or add 1 to its weight.

**Recommendation.** Look up the item's neighbours in the adjacency dictionary, compute support, confidence and lift for
each, drop neighbours below the minimum co-occurrence, sort by the chosen metric (ties: count, then name) and keep Top-K.
The recommendation network draws exactly the rows of this table; its edges always show co-occurrence counts.

**Reading lift.** Lift > 1: the two items are bought together more often than expected if they were independent;
lift = 1: exactly as often as expected; lift < 1: less often than expected. Frequent items (such as whole milk) can
share many baskets with another frequent item and still have lift below 1. Rare pairs can get unstable, very high lift,
which is why a minimum co-occurrence can be set. None of these measures shows causation.

**Complexity** (N baskets, kᵢ distinct items in basket i, R = Σkᵢ rows, V items, E edges, d neighbours):
SQL read O(R log R) · grouping O(R) · pair generation **O(Σkᵢ²)** · graph space **O(V + E)** ·
recommendation O(d) + sort **O(d log d)**.
"""
