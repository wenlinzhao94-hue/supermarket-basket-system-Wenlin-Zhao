"""Cleaning and preparation of raw basket records.

The cleaner validates every raw row, standardises item names, converts dates
from DD-MM-YYYY to ISO format, applies the selected duplicate-handling mode,
builds basket identifiers and aggregates repeated rows into ``observed_count``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from src.activity_logger import ActivityLogger
from src.data_loader import REQUIRED_COLUMNS
from src.validators import (
    MAX_ITEM_NAME_LENGTH,
    MAX_MEMBER_NUMBER,
    SOURCE_DATE_FORMAT,
    ValidationError,
    member_number_from_text,
)

PRESERVE_DUPLICATES = "preserve"
REMOVE_DUPLICATES = "remove"
DUPLICATE_MODES = {
    PRESERVE_DUPLICATES: "Preserve repeated records (default)",
    REMOVE_DUPLICATES: "Remove exact duplicates",
}

ROW_KEY = ["member_id", "transaction_date", "item_name"]


@dataclass
class CleaningResult:
    """Everything produced by one cleaning run."""

    valid_records: pd.DataFrame
    basket_items: pd.DataFrame
    rejected_records: pd.DataFrame
    report: dict[str, Any] = field(default_factory=dict)

    def report_frame(self) -> pd.DataFrame:
        """Return the cleaning report as a two-column table for display/export."""
        rows = [
            {"metric": key, "value": value}
            for key, value in self.report.items()
            if not isinstance(value, dict)
        ]
        for column, count in self.report.get("missing_values_by_column", {}).items():
            rows.append({"metric": f"missing_values_{column}", "value": count})
        return pd.DataFrame(rows, columns=["metric", "value"]).astype({"value": str})


class DataCleaner:
    """Turn raw CSV rows into validated, basket-level records.

    Duplicate modes
    ---------------
    ``preserve`` (default) keeps every valid row. Rows with the same member,
    date and item are aggregated into one basket item whose ``observed_count``
    is the number of times the row was observed in the file. The count is an
    observation count, not a confirmed purchase quantity.

    ``remove`` drops exact duplicates after standardisation, so every basket
    item has ``observed_count = 1``.
    """

    def __init__(
        self,
        duplicate_mode: str = PRESERVE_DUPLICATES,
        date_format: str = SOURCE_DATE_FORMAT,
        logger: ActivityLogger | None = None,
    ) -> None:
        if duplicate_mode not in DUPLICATE_MODES:
            raise ValidationError(
                f"Unknown duplicate mode '{duplicate_mode}'. " f"Choose one of: {', '.join(DUPLICATE_MODES)}."
            )
        self.duplicate_mode = duplicate_mode
        self.date_format = date_format
        self.logger = logger

    # ------------------------------------------------------------------ public
    def clean(self, raw: pd.DataFrame) -> CleaningResult:
        """Validate, standardise and aggregate a raw basket DataFrame."""
        missing_columns = [c for c in REQUIRED_COLUMNS if c not in raw.columns]
        if missing_columns:
            raise ValidationError(f"Missing required column(s): {', '.join(missing_columns)}")

        frame = raw.loc[:, list(REQUIRED_COLUMNS)].copy().reset_index(drop=True)
        # CSV line number of each row (line 1 is the header).
        frame.insert(0, "source_row", frame.index + 2)

        missing_by_column = self._missing_value_counts(frame)
        checks = self._validate_rows(frame)
        frame = pd.concat([frame, checks], axis=1)

        rejected_mask = frame["rejection_reason"] != ""
        rejected = frame.loc[
            rejected_mask, ["source_row", *REQUIRED_COLUMNS, "rejection_reason"]
        ].reset_index(drop=True)

        valid = frame.loc[~rejected_mask].copy()
        valid["member_id"] = valid["member_id"].astype("int64")
        valid = valid[["source_row", "member_id", "transaction_date", "item_name"]]

        duplicate_flags = valid.duplicated(subset=ROW_KEY, keep="first")
        exact_duplicates = int(duplicate_flags.sum())
        valid_before_mode = len(valid)
        if self.duplicate_mode == REMOVE_DUPLICATES:
            valid = valid.loc[~duplicate_flags]

        valid = valid.assign(
            basket_id=self.build_basket_ids(valid["member_id"], valid["transaction_date"])
        ).reset_index(drop=True)
        basket_items = self.aggregate_basket_items(valid)

        names_changed = int(
            (frame.loc[~rejected_mask, "itemDescription"] != frame.loc[~rejected_mask, "item_name"]).sum()
        )
        raw_items = frame["itemDescription"].dropna()
        report: dict[str, Any] = {
            "duplicate_mode": self.duplicate_mode,
            "duplicate_mode_description": DUPLICATE_MODES[self.duplicate_mode],
            "raw_records": len(frame),
            "valid_records": valid_before_mode,
            "rejected_records": len(rejected),
            "missing_values": int(sum(missing_by_column.values())),
            "invalid_dates": int(checks["_invalid_date"].sum()),
            "invalid_member_numbers": int(checks["_invalid_member"].sum()),
            "missing_item_names": int(checks["_missing_item"].sum()),
            "exact_duplicate_records": exact_duplicates,
            "records_name_standardised": names_changed,
            "unique_items_before_standardisation": int(raw_items.nunique()),
            "unique_items_after_standardisation": int(valid["item_name"].nunique()),
            "retained_records": len(valid),
            "retained_records_if_preserve": valid_before_mode,
            "retained_records_if_remove": valid_before_mode - exact_duplicates,
            "basket_item_rows": len(basket_items),
            "unique_members": int(valid["member_id"].nunique()),
            "unique_items": int(valid["item_name"].nunique()),
            "unique_baskets": int(valid["basket_id"].nunique()),
            "date_min": valid["transaction_date"].min() if len(valid) else "",
            "date_max": valid["transaction_date"].max() if len(valid) else "",
            "missing_values_by_column": missing_by_column,
        }
        result = CleaningResult(
            valid_records=valid,
            basket_items=basket_items,
            rejected_records=rejected,
            report=report,
        )
        if self.logger:
            self.logger.log_action(
                "DATA_CLEAN",
                f"mode={self.duplicate_mode} raw={report['raw_records']} "
                f"retained={report['retained_records']} rejected={report['rejected_records']} "
                f"duplicates={exact_duplicates} baskets={report['unique_baskets']}",
            )
        return result

    @staticmethod
    def build_basket_ids(member_ids: pd.Series, iso_dates: pd.Series) -> pd.Series:
        """Vectorised version of ``validators.make_basket_id``.

        ``B<member>-<YYYYMMDD>`` is unique per member and day and can always be
        rebuilt from the same two values.
        """
        return "B" + member_ids.astype(str) + "-" + iso_dates.str.replace("-", "", regex=False)

    @staticmethod
    def aggregate_basket_items(valid: pd.DataFrame) -> pd.DataFrame:
        """Group row-level records into one row per (basket, item)."""
        columns = ["basket_id", "member_id", "transaction_date", "item_name", "observed_count"]
        if valid.empty:
            return pd.DataFrame(columns=columns)
        grouped = (
            valid.groupby(["basket_id", "member_id", "transaction_date", "item_name"], sort=True)
            .size()
            .reset_index(name="observed_count")
        )
        grouped["observed_count"] = grouped["observed_count"].astype("int64")
        return grouped[columns]

    # ----------------------------------------------------------------- helpers
    @staticmethod
    def _is_blank(series: pd.Series) -> pd.Series:
        """True for nulls, empty strings and whitespace-only strings."""
        return series.isna() | series.fillna("").astype(str).str.strip().eq("")

    def _missing_value_counts(self, frame: pd.DataFrame) -> dict[str, int]:
        return {column: int(self._is_blank(frame[column]).sum()) for column in REQUIRED_COLUMNS}

    def _validate_rows(self, frame: pd.DataFrame) -> pd.DataFrame:
        """Return cleaned columns, per-row error flags and rejection reasons."""
        member_text = frame["Member_number"].fillna("").astype(str).str.strip()
        date_text = frame["Date"].fillna("").astype(str).str.strip()
        item_text = frame["itemDescription"].fillna("").astype(str)

        member_missing = member_text.eq("")
        member_digits = member_text.str.fullmatch(r"[0-9]+").fillna(False).astype(bool)
        # Exact Python integers (object dtype): never converted through float,
        # so large member numbers cannot lose digits or overflow silently.
        member_numbers = pd.Series(
            [member_number_from_text(text) for text in member_text], index=frame.index, dtype=object
        )
        member_valid = member_digits & member_numbers.notna()
        invalid_member = ~member_missing & ~member_valid

        date_missing = date_text.eq("")
        parsed = pd.to_datetime(date_text.where(~date_missing), format=self.date_format, errors="coerce")
        invalid_date = ~date_missing & parsed.isna()

        item_names = item_text.str.replace(r"\s+", " ", regex=True).str.strip().str.lower()
        item_missing = item_names.eq("")
        item_too_long = item_names.str.len().gt(MAX_ITEM_NAME_LENGTH)

        reasons = pd.Series([""] * len(frame), index=frame.index, dtype=object)

        def add_reason(mask: pd.Series, text: str) -> None:
            reasons.loc[mask] = reasons.loc[mask].map(lambda old: f"{old}; {text}" if old else text)

        add_reason(member_missing, "Missing member number")
        add_reason(
            invalid_member,
            f"Invalid member number (digits only, from 1 to {MAX_MEMBER_NUMBER})",
        )
        add_reason(date_missing, "Missing date")
        add_reason(invalid_date, f"Invalid date (expected {self.date_format})")
        add_reason(item_missing, "Missing item name")
        add_reason(item_too_long, f"Item name longer than {MAX_ITEM_NAME_LENGTH} characters")

        return pd.DataFrame(
            {
                "member_id": member_numbers.where(member_valid),
                "transaction_date": parsed.dt.strftime("%Y-%m-%d"),
                "item_name": item_names,
                "rejection_reason": reasons.astype(str),
                "_invalid_member": invalid_member,
                "_invalid_date": invalid_date,
                "_missing_item": item_missing,
            },
            index=frame.index,
        )
