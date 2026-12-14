"""Small, shared validation helpers.

These functions are used by the data cleaner (for CSV rows), by the
repository (for CRUD input) and by the user interface (for form input), so the
same rules apply everywhere. Each function either returns a clean value or
raises ``ValidationError`` with a clear English message.
"""

from __future__ import annotations

import re
from datetime import date, datetime

SOURCE_DATE_FORMAT = "%d-%m-%Y"
ISO_DATE_FORMAT = "%Y-%m-%d"
MAX_ITEM_NAME_LENGTH = 100
# observed_count limit: applies to every stored value, including the result of
# merging two rows (see BasketRepository and docs/DATABASE.md).
MAX_OBSERVED_COUNT = 1000
# Largest value of a SQLite INTEGER (signed 64-bit); upper limit for member numbers.
MAX_MEMBER_NUMBER = 9223372036854775807

_WHITESPACE_RUN = re.compile(r"\s+")
_DIGITS_ONLY = re.compile(r"[0-9]+")


class ValidationError(ValueError):
    """Raised when a value supplied by a file or a user is not valid."""


def normalise_item_name(name: object) -> str:
    """Return a standard item name: trimmed, single-spaced and lower case.

    Slashes, hyphens, dots, brackets and other characters are kept because they
    carry meaning (for example ``rolls/buns`` or ``uht-milk``). Different items
    are never merged here; only spacing and letter case change.
    """
    if name is None:
        raise ValidationError("Item name is missing.")
    text = _WHITESPACE_RUN.sub(" ", str(name)).strip().lower()
    if not text:
        raise ValidationError("Item name cannot be empty.")
    if len(text) > MAX_ITEM_NAME_LENGTH:
        raise ValidationError(f"Item name is too long (maximum {MAX_ITEM_NAME_LENGTH} characters).")
    return text


def member_number_from_text(text: str) -> int | None:
    """Exact integer value of a digits-only member number, or ``None`` if invalid.

    The text is converted with Python ``int`` (never through ``float``), so
    large numbers keep every digit. Values outside 1..``MAX_MEMBER_NUMBER``
    (the largest SQLite INTEGER) return ``None``. Very long inputs are
    rejected by length first, so no huge string is ever converted.
    """
    if not _DIGITS_ONLY.fullmatch(text):
        return None
    significant = text.lstrip("0")
    if not significant or len(significant) > len(str(MAX_MEMBER_NUMBER)):
        return None
    number = int(significant)
    return number if 0 < number <= MAX_MEMBER_NUMBER else None


def validate_member_number(value: object) -> int:
    """Return a member number as a positive integer (1 to 9223372036854775807).

    Only whole numbers written with digits are accepted, so values such as
    ``"12a"``, ``"-5"``, ``"3.5"``, ``1808.0`` or ``"1; DROP TABLE"`` are
    rejected. The upper limit is the largest value SQLite can store in an
    INTEGER column; larger numbers are rejected instead of being rounded.
    The same rule is used for CSV rows (``DataCleaner``) and CRUD input.
    """
    if value is None:
        raise ValidationError("Member number is missing.")
    if isinstance(value, bool):
        raise ValidationError("Member number must be a whole number.")
    if isinstance(value, int):
        if value <= 0:
            raise ValidationError("Member number must be greater than zero.")
        if value > MAX_MEMBER_NUMBER:
            raise ValidationError(f"Member number is too large (maximum {MAX_MEMBER_NUMBER}).")
        return value
    text = str(value).strip()
    if not text:
        raise ValidationError("Member number cannot be empty.")
    if not _DIGITS_ONLY.fullmatch(text):
        raise ValidationError(f"Member number '{text[:30]}' must contain digits only (for example 1808).")
    number = member_number_from_text(text)
    if number is None:
        if not text.lstrip("0"):
            raise ValidationError("Member number must be greater than zero.")
        raise ValidationError(f"Member number is too large (maximum {MAX_MEMBER_NUMBER}).")
    return number


def parse_source_date(text: object, date_format: str = SOURCE_DATE_FORMAT) -> date:
    """Parse a date from the CSV using an explicit format (default DD-MM-YYYY).

    The format is never guessed, so ``03-04-2015`` always means 3 April 2015.
    """
    if text is None:
        raise ValidationError("Date is missing.")
    value = str(text).strip()
    if not value:
        raise ValidationError("Date cannot be empty.")
    try:
        return datetime.strptime(value, date_format).date()
    except ValueError as error:
        raise ValidationError(f"Date '{value}' does not match the expected format {date_format}.") from error


def parse_iso_date(value: object) -> date:
    """Return a ``date`` from a ``date`` object or a ``YYYY-MM-DD`` string."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value is None:
        raise ValidationError("Date is missing.")
    text = str(value).strip()
    if not text:
        raise ValidationError("Date cannot be empty.")
    try:
        return datetime.strptime(text, ISO_DATE_FORMAT).date()
    except ValueError as error:
        raise ValidationError(f"Date '{text}' is not a valid date in the format YYYY-MM-DD.") from error


def to_iso(value: object) -> str:
    """Convert a date value to the ``YYYY-MM-DD`` text stored in SQLite."""
    return parse_iso_date(value).strftime(ISO_DATE_FORMAT)


def validate_observed_count(value: object) -> int:
    """Return a positive whole-number observed count (1 to MAX_OBSERVED_COUNT)."""
    if isinstance(value, bool) or value is None:
        raise ValidationError("Observed count must be a whole number.")
    if isinstance(value, float):
        if not value.is_integer():
            raise ValidationError("Observed count must be a whole number, not a decimal.")
        value = int(value)
    if isinstance(value, str):
        text = value.strip()
        if not re.fullmatch(r"-?[0-9]+", text):
            raise ValidationError(f"Observed count '{text[:30]}' must be a whole number.")
        if len(text.lstrip("-0")) > 6:  # avoid converting very long digit strings
            raise ValidationError(f"Observed count cannot be larger than {MAX_OBSERVED_COUNT}.")
        value = int(text)
    if not isinstance(value, int):
        raise ValidationError("Observed count must be a whole number.")
    if value <= 0:
        raise ValidationError("Observed count must be at least 1.")
    if value > MAX_OBSERVED_COUNT:
        raise ValidationError(f"Observed count cannot be larger than {MAX_OBSERVED_COUNT}.")
    return value


def validate_date_range(start: object, end: object) -> tuple[str, str]:
    """Validate a start/end pair and return both as ISO strings."""
    start_date = parse_iso_date(start)
    end_date = parse_iso_date(end)
    if start_date > end_date:
        raise ValidationError("The start date must be on or before the end date.")
    return start_date.strftime(ISO_DATE_FORMAT), end_date.strftime(ISO_DATE_FORMAT)


def make_basket_id(member_id: int, iso_date: str) -> str:
    """Build the stable basket identifier from a member number and a date.

    Example: member 1808 on 2015-07-21 gives ``B1808-20150721``. The same inputs
    always give the same identifier, so baskets can be rebuilt reproducibly.
    """
    member = validate_member_number(member_id)
    day = parse_iso_date(iso_date)
    return f"B{member}-{day.strftime('%Y%m%d')}"


def validate_positive_int(value: object, name: str, maximum: int | None = None) -> int:
    """Validate a positive whole number such as Top-K or a basket size bound."""
    if isinstance(value, bool):
        raise ValidationError(f"{name} must be a whole number.")
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError) as error:
        raise ValidationError(f"{name} must be a whole number.") from error
    if number <= 0:
        raise ValidationError(f"{name} must be at least 1.")
    if maximum is not None and number > maximum:
        raise ValidationError(f"{name} cannot be larger than {maximum}.")
    return number
