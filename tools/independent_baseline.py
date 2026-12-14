"""Independent baseline calculation straight from the CSV file.

This module deliberately does NOT import anything from ``src``. It reads the
CSV with the standard ``csv`` module and recomputes the key dataset figures
with plain Python (dictionaries, sets, ``collections.Counter`` and
``itertools.combinations``). The evidence script and the tests compare these
numbers with the figures produced by the system (pandas + SQLite +
NetworkX), so an error in the system's pipeline would show up as a mismatch
instead of being copied into the expected values.

The cleaning rules are re-implemented in the simplest possible form:
* member number: digits only, 1 .. 9223372036854775807;
* date: exactly DD-MM-YYYY;
* item name: whitespace runs collapsed, trimmed, lower case, 1..100 characters;
* basket = member + date; duplicate rows (same member, date, item) are kept
  in "preserve" mode and dropped in "remove" mode.

Usage:
    python tools/independent_baseline.py [path/to/file.csv] [--mode preserve|remove]
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from datetime import datetime
from itertools import combinations
from pathlib import Path

MAX_MEMBER = 9223372036854775807
_SPACES = re.compile(r"\s+")


def _member(text: str) -> int | None:
    text = text.strip()
    if not re.fullmatch(r"[0-9]+", text) or len(text.lstrip("0")) > 19:
        return None
    value = int(text)
    return value if 0 < value <= MAX_MEMBER else None


def _date(text: str) -> str | None:
    try:
        return datetime.strptime(text.strip(), "%d-%m-%Y").date().isoformat()
    except ValueError:
        return None


def _item(text: str) -> str | None:
    name = _SPACES.sub(" ", text).strip().lower()
    return name if 0 < len(name) <= 100 else None


def compute_baseline(csv_path: Path | str, mode: str = "preserve") -> dict:
    """Return the baseline figures for ``csv_path`` in the given duplicate mode."""
    if mode not in ("preserve", "remove"):
        raise ValueError("mode must be 'preserve' or 'remove'")
    raw_records = 0
    rejected = 0
    standardised = 0
    rows: list[tuple[int, str, str]] = []
    with open(csv_path, newline="", encoding="utf-8-sig") as handle:
        for record in csv.DictReader(handle):
            raw_records += 1
            member = _member(record.get("Member_number") or "")
            day = _date(record.get("Date") or "")
            original = record.get("itemDescription") or ""
            item = _item(original)
            if member is None or day is None or item is None:
                rejected += 1
                continue
            if original != item:
                standardised += 1
            rows.append((member, day, item))

    duplicates = len(rows) - len(set(rows))
    if mode == "remove":
        seen: set[tuple[int, str, str]] = set()
        kept = []
        for row in rows:
            if row not in seen:
                seen.add(row)
                kept.append(row)
        rows = kept

    # basket -> item -> observed count
    baskets: dict[tuple[int, str], Counter] = defaultdict(Counter)
    for member, day, item in rows:
        baskets[(member, day)][item] += 1

    item_records = Counter(item for _, _, item in rows)
    item_baskets = Counter(item for contents in baskets.values() for item in contents)
    sizes = [sum(contents.values()) for contents in baskets.values()]
    pair_counts: Counter = Counter()
    for contents in baskets.values():
        for pair in combinations(sorted(contents), 2):
            pair_counts[pair] += 1

    total_baskets = len(baskets)

    def lift(item_a: str, item_b: str) -> float | None:
        pair = tuple(sorted((item_a, item_b)))
        both = pair_counts.get(pair, 0)
        if not both:
            return None
        confidence = both / item_baskets[item_a]
        return confidence / (item_baskets[item_b] / total_baskets)

    dates = sorted(day for _, day in baskets)
    top_items = sorted(item_records.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
    top_pairs = sorted(pair_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:5]
    return {
        "source_file": Path(csv_path).name,
        "duplicate_mode": mode,
        "raw_records": raw_records,
        "rejected_records": rejected,
        "observed_records": len(rows),
        "unique_members": len({member for member, _, _ in rows}),
        "unique_items": len(item_records),
        "total_baskets": total_baskets,
        "exact_duplicate_records": duplicates,
        "basket_item_rows": sum(len(contents) for contents in baskets.values()),
        "records_name_standardised": standardised,
        "average_basket_size": round(sum(sizes) / total_baskets, 4) if total_baskets else 0.0,
        "min_basket_size": min(sizes) if sizes else 0,
        "max_basket_size": max(sizes) if sizes else 0,
        "date_min": dates[0] if dates else None,
        "date_max": dates[-1] if dates else None,
        "graph_nodes": len(item_baskets),
        "graph_edges": len(pair_counts),
        "top_items": [[name, count] for name, count in top_items],
        "top_pairs": [[a, b, count] for (a, b), count in top_pairs],
        "lift_whole_milk_other_vegetables": lift("whole milk", "other vegetables"),
        "matrix_shape": [total_baskets, len(item_baskets)],
    }


def main() -> int:
    default_csv = Path(__file__).resolve().parent.parent / "data" / "Supermarket_dataset_PAI.csv"
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("csv", nargs="?", default=str(default_csv))
    parser.add_argument("--mode", choices=("preserve", "remove"), default="preserve")
    args = parser.parse_args()
    print(json.dumps(compute_baseline(args.csv, args.mode), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
