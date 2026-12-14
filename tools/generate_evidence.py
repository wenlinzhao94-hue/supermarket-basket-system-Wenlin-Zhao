"""Generate evidence files from a separate, temporary evidence database.

The user's application database (``database/supermarket.db``) is NEVER opened
for writing and never changed by this script. Every run:

1. creates a new temporary SQLite database;
2. fills it either
   * from the original CSV with an explicit duplicate mode (default), or
   * from a read-only copy of an existing database (``--database``), e.g. to
     document a database after CRUD edits;
3. computes every table, chart and the AI-ready matrix from that ONE database
   state, and records the data source, SHA-256, duplicate mode and
   ``data_version`` in ``evidence/evidence_metadata.json``;
4. in CSV mode, compares the system's figures with an independent
   recalculation from the CSV (``tools/independent_baseline.py``, plain
   Python without the ``src`` package);
5. writes every output into a private staging folder first; only when the
   whole run has succeeded are the files moved into the output folders
   (``commit_outputs``). The list of generated files and their SHA-256 is
   stored in ``evidence_metadata.json``. On the next run into the same output
   folders, files that the previous run generated but this run did not (for
   example the cleaning report after switching to a database snapshot) are
   removed - but only if they are listed in that manifest and still have the
   recorded hash. Files the user created or edited are never deleted; a user
   file that would be overwritten is first renamed to
   ``<name>.preserved-<timestamp><suffix>``. If a run fails, the output
   folders are left exactly as they were;
6. deletes the temporary database and staging folder.

Usage (from the project folder):
    python tools/generate_evidence.py                         # original CSV, preserve mode
    python tools/generate_evidence.py --mode remove           # original CSV, remove mode
    python tools/generate_evidence.py --database path.db      # snapshot of an existing database
    python tools/generate_evidence.py --output-dir somewhere  # write outputs elsewhere

Outputs (relative to the output folder, default: the project folder)
    exports/cleaned_supermarket_data.csv, exports/rejected_records.csv (CSV mode),
    exports/ai_ready_basket_matrix.csv
    charts/01_...png to 08_...png (300 DPI)
    evidence/evidence_metadata.json, evidence/baseline_verification.csv,
    evidence/cleaning_report.csv/.json (CSV mode), evidence/analytics/*.csv,
    evidence/algorithm/*.csv, evidence/analysis_results.md

Expected values are never written into this script: every number comes from
the evidence database or from the independent recalculation.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import platform
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from tools.environment_info import (  # noqa: E402
    CORE_PACKAGES,
    OPTIONAL_PACKAGES,
    core_dependency_error,
    missing_core_packages,
    package_versions,
)

_MISSING_CORE = missing_core_packages()
if _MISSING_CORE:  # stop with a clear message instead of an ImportError traceback
    raise SystemExit(core_dependency_error(_MISSING_CORE))

import pandas as pd  # noqa: E402

from src.app_config import AppConfig  # noqa: E402
from src.data_cleaner import DUPLICATE_MODES  # noqa: E402
from src.system_services import PreparedDataset, SystemServices  # noqa: E402
from tools.independent_baseline import compute_baseline  # noqa: E402

DATA_SOURCE_CSV = "csv"
DATA_SOURCE_SNAPSHOT = "database_snapshot"
METADATA_NAME = "evidence_metadata.json"
OUTPUT_CATEGORIES = ("exports", "charts", "evidence")
VERIFICATION_COLUMNS = ["check", "independent_baseline", "computed_by_system", "result"]


def markdown_table(frame: pd.DataFrame, max_rows: int = 20) -> str:
    """Small Markdown table writer (avoids an extra 'tabulate' dependency)."""
    if frame.empty:
        return "_No rows._"
    data = frame.head(max_rows)
    header = "| " + " | ".join(str(c) for c in data.columns) + " |"
    rule = "|" + "---|" * len(data.columns)
    rows = ["| " + " | ".join(str(v) for v in row) + " |" for row in data.itertuples(index=False)]
    return "\n".join([header, rule, *rows])


def sha256_of(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def copy_database_read_only(source: Path, target: Path) -> None:
    """Copy ``source`` to ``target`` through a read-only connection (SQLite backup API)."""
    if not Path(source).is_file():
        raise FileNotFoundError(f"Database snapshot not found: {source}")
    reader = sqlite3.connect(f"{Path(source).resolve().as_uri()}?mode=ro", uri=True)
    writer = sqlite3.connect(target)
    try:
        reader.backup(writer)
    finally:
        writer.close()
        reader.close()


def output_targets(base: AppConfig, output_root: Path | None) -> dict[str, Path]:
    """Final output folders: ``output_root/<category>`` or the folders in config.json."""
    if output_root:
        root = Path(output_root)
        return {category: root / category for category in OUTPUT_CATEGORIES}
    return {"exports": base.exports_dir, "charts": base.charts_dir, "evidence": base.evidence_dir}


def evidence_config(base: AppConfig, work_dir: Path, output_root: Path | None) -> AppConfig:
    """Configuration whose database and outputs live in ``work_dir`` (never the user's database).

    Outputs go to ``work_dir/staging/<category>`` and are moved to their final
    folders by ``commit_outputs`` only after the run has succeeded. The log
    is written directly to its final folder.
    """
    staging = work_dir / "staging"
    return dataclasses.replace(
        base,
        database_path=work_dir / "evidence.db",
        backups_dir=work_dir / "backups",
        uploads_dir=work_dir / "uploads",
        exports_dir=staging / "exports",
        charts_dir=staging / "charts",
        evidence_dir=staging / "evidence",
        logs_dir=Path(output_root) / "logs" if output_root else base.logs_dir,
    )


def _manifest_target(key: str, targets: dict[str, Path]) -> Path | None:
    """Resolve a manifest key such as 'charts/01_top_items.png'; None if it is not safe."""
    category, _, relative = key.partition("/")
    relative_path = Path(relative)
    # anchor also catches Windows root-relative ("\etc") and drive-relative ("C:x") paths
    if (category not in targets or not relative or relative_path.is_absolute()
            or relative_path.anchor or ".." in relative_path.parts):
        return None
    return targets[category] / relative_path


def read_previous_manifest(evidence_dir: Path) -> dict[str, set[str]]:
    """``{key: {sha256, ...}}`` of the files an earlier run generated (empty if unknown).

    A complete manifest has one hash per file. A manifest left by an
    interrupted commit (status 'incomplete') lists both the old and the new
    hash, so the next run still recognises every file it may have written.
    """
    path = Path(evidence_dir) / METADATA_NAME
    manifest: dict[str, set[str]] = {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        for entry in data.get("generated_files", []):
            manifest.setdefault(str(entry["path"]), set()).add(str(entry["sha256"]))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}
    return manifest


def _write_json_atomically(path: Path, data: dict[str, Any]) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def commit_outputs(staging: Path, targets: dict[str, Path], meta: dict[str, Any]) -> dict[str, Any]:
    """Move staged files into place, remove stale generated files and write the metadata.

    * Only files listed in the previous manifest AND unchanged since (same
      SHA-256) are removed when this run did not generate them again.
    * A file at a target path that was not generated by the previous run (or
      was edited since) is renamed to ``.preserved-<timestamp>`` before being
      replaced, so user files are never lost.
    * Before any file is touched the metadata is replaced by an 'incomplete'
      manifest (old and new hashes). The final metadata with status
      'complete' is written last, so an interrupted commit never looks
      complete and the next run can still clean up after it.
    """
    previous = read_previous_manifest(targets["evidence"])
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    staged: dict[str, Path] = {}
    for category in OUTPUT_CATEGORIES:
        folder = staging / category
        if folder.is_dir():
            for file in sorted(folder.rglob("*")):
                if file.is_file():
                    staged[f"{category}/{file.relative_to(folder).as_posix()}"] = file
    staged.pop(f"evidence/{METADATA_NAME}", None)

    digests = {key: sha256_of(file) for key, file in staged.items()}
    metadata_path = targets["evidence"] / METADATA_NAME
    metadata_path.parent.mkdir(parents=True, exist_ok=True)
    pending = [{"path": key, "sha256": digest} for key, hashes in previous.items() for digest in hashes]
    pending += [{"path": key, "sha256": digest} for key, digest in digests.items()]
    _write_json_atomically(
        metadata_path,
        {"status": "incomplete", "note": "Evidence generation was interrupted.", "generated_files": pending},
    )

    generated, preserved = [], []
    for key, file in staged.items():
        target = _manifest_target(key, targets)
        target.parent.mkdir(parents=True, exist_ok=True)
        digest = digests[key]
        current = sha256_of(target) if target.is_file() else None
        if target.exists() and current != digest and current not in previous.get(key, set()):
            backup = target.with_name(f"{target.stem}.preserved-{stamp}{target.suffix}")
            target.replace(backup)
            category = key.split("/")[0]
            preserved.append(f"{category}/{backup.relative_to(targets[category]).as_posix()}")
        temporary = target.with_name(f".{target.name}.tmp")
        shutil.copy2(file, temporary)
        os.replace(temporary, target)
        generated.append({"path": key, "sha256": digest, "bytes": target.stat().st_size})

    removed, kept_modified = [], []
    for key, old_hashes in sorted(previous.items()):
        if key in staged:
            continue
        target = _manifest_target(key, targets)
        if target is None or not target.is_file():
            continue
        if sha256_of(target) in old_hashes:
            target.unlink()
            removed.append(key)
        else:
            kept_modified.append(key)

    meta["generated_files"] = generated
    meta["removed_stale_files"] = removed
    meta["kept_modified_files"] = kept_modified
    meta["preserved_user_files"] = preserved
    meta["status"] = "complete"
    _write_json_atomically(metadata_path, meta)
    return meta


def _check(rows: list[dict[str, Any]], name: str, expected: Any, actual: Any) -> None:
    """Append one comparison row (floats compared with a 1e-6 tolerance)."""
    if isinstance(expected, float) or isinstance(actual, float):
        same = expected is not None and actual is not None and abs(float(expected) - float(actual)) < 1e-6
    else:
        same = expected == actual
    rows.append(
        {
            "check": name,
            "independent_baseline": expected,
            "computed_by_system": actual,
            "result": "MATCH" if same else "DIFFERENT",
        }
    )


def baseline_rows(baseline: dict[str, Any], system: dict[str, Any]) -> list[dict[str, Any]]:
    """Compare the independent recalculation with the system's figures."""
    rows: list[dict[str, Any]] = []
    for key in (
        "observed_records",
        "rejected_records",
        "unique_members",
        "unique_items",
        "total_baskets",
        "exact_duplicate_records",
        "basket_item_rows",
        "records_name_standardised",
        "average_basket_size",
        "min_basket_size",
        "max_basket_size",
        "date_min",
        "date_max",
        "graph_nodes",
        "graph_edges",
    ):
        _check(rows, key, baseline[key], system[key])
    for position, (name, count) in enumerate(baseline["top_items"], start=1):
        actual = system["top_items"][position - 1] if len(system["top_items"]) >= position else None
        _check(rows, f"top item {position}", f"{name} = {count}", actual)
    for position, (item_a, item_b, count) in enumerate(baseline["top_pairs"], start=1):
        actual = system["top_pairs"][position - 1] if len(system["top_pairs"]) >= position else None
        _check(rows, f"top pair {position}", f"{item_a} + {item_b} = {count}", actual)
    expected_lift = baseline["lift_whole_milk_other_vegetables"]
    actual_lift = system["lift_whole_milk_other_vegetables"]
    _check(
        rows,
        "lift(whole milk -> other vegetables)",
        None if expected_lift is None else round(expected_lift, 6),
        None if actual_lift is None else round(actual_lift, 6),
    )
    _check(rows, "matrix shape", "x".join(map(str, baseline["matrix_shape"])), system["matrix_shape"])
    return rows


def generate_evidence(
    base_config: AppConfig,
    duplicate_mode: str = "preserve",
    source_csv: Path | None = None,
    database_snapshot: Path | None = None,
    output_root: Path | None = None,
    benchmark_repeats: int = 5,
) -> dict[str, Any]:
    """Create all evidence files from one temporary database and return a summary.

    Returns a dict with ``metadata``, ``verification`` (DataFrame), ``passed``
    (bool) and ``output_dirs``. The database named in ``base_config`` is not
    opened; a ``database_snapshot`` is only read.
    """
    if duplicate_mode not in DUPLICATE_MODES:
        raise ValueError(f"Unknown duplicate mode '{duplicate_mode}'. Use one of {DUPLICATE_MODES}.")
    source_csv = Path(source_csv) if source_csv else base_config.default_csv
    targets = output_targets(base_config, output_root)
    work_dir = Path(tempfile.mkdtemp(prefix="sbs_evidence_"))
    services: SystemServices | None = None
    try:
        config = evidence_config(base_config, work_dir, output_root)
        services = SystemServices.build(config)
        prepared: PreparedDataset | None = None
        if database_snapshot:
            copy_database_read_only(Path(database_snapshot), config.database_path)
            services.database.initialise_schema()  # CREATE ... IF NOT EXISTS keeps the copied data
            source = {
                "data_source": DATA_SOURCE_SNAPSHOT,
                "duplicate_mode": services.repository.get_metadata("duplicate_mode", "unknown"),
                "source_name": Path(database_snapshot).name,
                "source_sha256": sha256_of(Path(database_snapshot)),
            }
        else:
            services.database.initialise_schema()
            prepared = services.prepare_from_path(source_csv, duplicate_mode)
            services.import_prepared(prepared, make_backup=False)
            source = {
                "data_source": DATA_SOURCE_CSV,
                "duplicate_mode": duplicate_mode,
                "source_name": source_csv.name,
                "source_sha256": prepared.source_sha256,
            }
        summary = _write_all(services, config, prepared, source, source_csv, benchmark_repeats)
        summary["metadata"] = commit_outputs(work_dir / "staging", targets, summary["metadata"])
        summary["output_dirs"] = targets
        return summary
    finally:
        if services is not None:
            services.logger.close()
        shutil.rmtree(work_dir, ignore_errors=True)


def _write_all(
    services: SystemServices,
    config: AppConfig,
    prepared: PreparedDataset | None,
    source: dict[str, str],
    source_csv: Path,
    benchmark_repeats: int,
) -> dict[str, Any]:
    evidence = config.evidence_dir
    analytics_dir = evidence / "analytics"
    algorithm_dir = evidence / "algorithm"
    for folder in (evidence, analytics_dir, algorithm_dir, config.exports_dir, config.charts_dir):
        folder.mkdir(parents=True, exist_ok=True)
    exporter = services.exporter
    duplicate_mode = source["duplicate_mode"]
    meta: dict[str, Any] = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        **source,
        "evidence_database": "temporary database, deleted after the run (the user database is not used)",
        "data_version": services.repository.data_version(),
        "table_counts": services.database.table_counts(),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "packages": package_versions(CORE_PACKAGES + OPTIONAL_PACKAGES),
        "not_generated": [],
    }
    not_generated: list[dict[str, str]] = meta["not_generated"]
    csv_hash_before = sha256_of(source_csv) if prepared is not None else None

    # ---------------------------------------------------------- cleaning (CSV mode only)
    mode_comparison = pd.DataFrame()
    changed = pd.DataFrame()
    if prepared is not None:
        exporter.export_dataframe(prepared.result.valid_records, "cleaned_supermarket_data", timestamp=False)
        exporter.export_dataframe(prepared.result.rejected_records, "rejected_records", timestamp=False)
        report_csv, report_json = exporter.export_cleaning_report(prepared.result.report, timestamp=False)
        report_csv.replace(evidence / "cleaning_report.csv")
        report_json.replace(evidence / "cleaning_report.json")
        other_mode = "remove" if duplicate_mode == "preserve" else "preserve"
        other = services.prepare_from_path(source_csv, other_mode)
        keys = (
            "raw_records",
            "retained_records",
            "rejected_records",
            "exact_duplicate_records",
            "basket_item_rows",
            "unique_baskets",
            "unique_members",
            "unique_items",
        )
        by_mode = {p.result.report["duplicate_mode"]: p for p in (prepared, other)}
        mode_comparison = pd.DataFrame(
            [
                {"duplicate_mode": mode, **{key: by_mode[mode].result.report[key] for key in keys}}
                for mode in ("preserve", "remove")
            ]
        )
        exporter.export_dataframe(
            mode_comparison, "duplicate_mode_comparison", timestamp=False, folder=evidence
        )
        raw_names = prepared.raw["itemDescription"].fillna("")
        normalised = raw_names.str.replace(r"\s+", " ", regex=True).str.strip().str.lower()
        changed = (
            raw_names.loc[raw_names != normalised]
            .value_counts()
            .rename_axis("original_name")
            .reset_index(name="records")
        )
        exporter.export_dataframe(changed, "standardised_item_names", timestamp=False, folder=evidence)
    else:
        not_generated.append(
            {
                "output": "cleaned dataset, rejected records, cleaning report, duplicate-mode comparison, "
                "standardised item names, independent CSV baseline comparison",
                "reason": "The data source is a database snapshot, not a CSV file; these outputs describe a CSV.",
            }
        )

    # --------------------------------------------------------- analytics
    analytics = services.analytics
    overview = analytics.overview()
    popularity = analytics.item_popularity(top_n=None)
    top_items = list(popularity["item_name"].head(4))  # chosen from the data, not hard-coded
    focus = top_items[0] if top_items else None
    focus_file = exporter.safe_name(focus) if focus else ""
    tables = {
        "overview_statistics": exporter.overview_frame(overview),
        "item_popularity": popularity,
        "least_frequent_items": analytics.item_popularity(top_n=10, least=True),
        "member_activity_top20": analytics.member_activity(top_n=20),
        "monthly_activity": analytics.monthly_activity(),
        "yearly_comparison": analytics.yearly_comparison(),
        "daily_activity": analytics.daily_activity(),
        "basket_size_distribution": analytics.basket_size_distribution(),
        "distinct_items_distribution": analytics.basket_size_distribution(by="distinct_items"),
        "largest_baskets": analytics.largest_baskets(top_n=5),
        "repeat_purchases_top20": analytics.repeat_purchases(top_n=20),
        "repeat_purchase_by_item": analytics.repeat_purchase_by_item(top_n=None),
        "repeat_purchase_summary": exporter.overview_frame(analytics.repeat_purchase_summary()),
        "item_pairs_sql_top20": analytics.item_pairs_sql(top_n=20),
    }
    if focus:
        tables[f"{focus_file}_monthly_trend"] = analytics.item_monthly_trend(item_name=focus)
    else:
        not_generated.append(
            {
                "output": "top-item monthly trend (table and chart 08), recommendation network (chart 06)",
                "reason": "The database contains no basket items, so there is no top item.",
            }
        )
    for name, frame in tables.items():
        exporter.export_dataframe(frame, name, timestamp=False, folder=analytics_dir)

    # --------------------------------------------------------- algorithm
    algorithms = services.algorithms
    build = algorithms.build_from_database()
    graph = build.graph
    graph_summary = algorithms.graph_summary(graph)
    pairs = algorithms.top_pairs(graph, 20)
    exporter.export_dataframe(pairs, "graph_top_pairs", timestamp=False, folder=algorithm_dir)
    recommendation_frames = []
    for item in top_items:
        if not graph.has_node(item):
            continue
        for sort_by, minimum in (("cooccurrence", 1), ("confidence", 1), ("lift", 20)):
            result = algorithms.recommend(graph, item, 10, sort_by, minimum)
            recommendation_frames.append(
                result.table.assign(
                    sort_by=sort_by, min_cooccurrence=minimum, seconds=round(result.seconds, 6)
                )
            )
    all_recommendations = (
        pd.concat(recommendation_frames, ignore_index=True) if recommendation_frames else pd.DataFrame()
    )
    exporter.export_dataframe(all_recommendations, "recommendations", timestamp=False, folder=algorithm_dir)
    benchmark = algorithms.benchmark(repeats=benchmark_repeats)
    exporter.export_dataframe(benchmark, "graph_build_benchmark", timestamp=False, folder=algorithm_dir)
    sql_pairs = analytics.item_pairs_sql(top_n=None)
    graph_pairs = algorithms.top_pairs(graph, max(1, graph.number_of_edges()))
    cross_check_equal = sorted(
        zip(sql_pairs.item_a, sql_pairs.item_b, sql_pairs.cooccurrence_baskets)
    ) == sorted(zip(graph_pairs.item_a, graph_pairs.item_b, graph_pairs.cooccurrence_baskets))
    matrix = algorithms.binary_matrix()
    exporter.export_dataframe(matrix, "ai_ready_basket_matrix", index=True, timestamp=False)

    # ------------------------------------------------------------ charts
    charts = services.charts
    figures = {
        "01_top_items.png": charts.top_items_chart(popularity.head(10)),
        "02_monthly_basket_activity.png": charts.monthly_activity_chart(tables["monthly_activity"]),
        "03_top_members.png": charts.top_members_chart(analytics.member_activity(top_n=10)),
        "04_basket_size_distribution.png": charts.basket_size_chart(tables["basket_size_distribution"]),
        "05_item_combinations.png": charts.item_pairs_chart(pairs.head(10)),
        "07_strongest_relationships_network.png": charts.network_chart(
            algorithms.strongest_subgraph(graph, 20),
            "Global Network: the Strongest Co-occurrence Pairs (Top 20 Edges)",
            note="Global view of all items in the data; not tied to one selected item.",
        ),
    }
    if focus and graph.has_node(focus):
        top_k = config.network_top_k
        table = algorithms.recommend(graph, focus, top_k, "cooccurrence", 1).table
        if table.empty:
            not_generated.append(
                {
                    "output": "recommendation network (chart 06)",
                    "reason": f"'{focus}' has no related items (it never shares a basket with another item).",
                }
            )
        else:
            figures["06_cooccurrence_network.png"] = charts.network_chart(
                algorithms.recommendation_subgraph(graph, focus, table),
                f"Co-occurrence Network: {focus} and its Top-{len(table)} Related Items",
                focus,
                note=f"Items shown: Top-{top_k} ranked by co-occurrence count, minimum co-occurrence 1. "
                "Edge width/label = co-occurrence count (baskets with both items).",
            )
        figures[f"08_{focus_file}_monthly_trend.png"] = charts.item_trend_chart(
            tables[f"{focus_file}_monthly_trend"], focus
        )
    chart_paths = [charts.save(figure, name) for name, figure in sorted(figures.items())]

    # ------------------------------------------------------ verification
    milk_vs_veg = algorithms.pair_metrics(graph, "whole milk", "other vegetables")  # safe if missing
    if not milk_vs_veg["cooccurrence_count"]:
        not_generated.append(
            {
                "output": "lift(whole milk -> other vegetables)",
                "reason": "This item pair does not occur in the data; the value is recorded as None.",
            }
        )
    report = prepared.result.report if prepared is not None else {}
    system_figures = {
        "observed_records": overview["total_observed_records"],
        "rejected_records": report.get("rejected_records"),
        "unique_members": overview["unique_members"],
        "unique_items": overview["unique_items"],
        "total_baskets": overview["total_baskets"],
        "exact_duplicate_records": report.get("exact_duplicate_records"),
        "basket_item_rows": overview["basket_item_rows"],
        "records_name_standardised": report.get("records_name_standardised"),
        "average_basket_size": round(float(overview["average_basket_size"] or 0), 4),
        "min_basket_size": overview["min_basket_size"],
        "max_basket_size": overview["max_basket_size"],
        "date_min": overview["first_date"],
        "date_max": overview["last_date"],
        "graph_nodes": graph_summary["nodes"],
        "graph_edges": graph_summary["edges"],
        "top_items": [f"{r.item_name} = {r.purchase_records}" for r in popularity.head(5).itertuples()],
        "top_pairs": [
            f"{r.item_a} + {r.item_b} = {r.cooccurrence_baskets}" for r in pairs.head(5).itertuples()
        ],
        "lift_whole_milk_other_vegetables": (
            milk_vs_veg["lift"] if milk_vs_veg["cooccurrence_count"] else None
        ),
        "matrix_shape": f"{matrix.shape[0]}x{matrix.shape[1]}",
    }
    rows: list[dict[str, Any]] = []
    if prepared is not None:
        rows.extend(baseline_rows(compute_baseline(source_csv, duplicate_mode), system_figures))
    # Internal consistency checks: valid for any data state, including a CRUD-edited snapshot.
    integrity = services.database.integrity_report()
    _check(rows, "SQL self-join pairs = graph edges (all pairs)", True, cross_check_equal)
    _check(rows, "matrix 1s = basket-item rows", int(overview["basket_item_rows"]), int(matrix.values.sum()))
    _check(rows, "matrix rows = baskets", int(overview["total_baskets"]), int(matrix.shape[0]))
    _check(rows, "matrix columns = graph nodes", int(graph_summary["nodes"]), int(matrix.shape[1]))
    _check(rows, "SQLite integrity_check", "ok", integrity["integrity_check"])
    _check(rows, "foreign-key violations", 0, integrity["foreign_key_violations"])
    _check(rows, "matrix values only 0/1", True, bool(set(pd.unique(matrix.values.ravel())) <= {0, 1}))
    _check(rows, "matrix has no identifier column", True, "basket_id" not in matrix.columns)
    if prepared is not None:
        _check(rows, "source CSV unchanged by the run (SHA-256)", csv_hash_before, sha256_of(source_csv))
    verification = pd.DataFrame(rows, columns=VERIFICATION_COLUMNS)
    exporter.export_dataframe(verification, "baseline_verification", timestamp=False, folder=evidence)
    passed = bool((verification["result"] == "MATCH").all())
    meta["verification_passed"] = passed
    meta["lift_whole_milk_other_vegetables"] = system_figures["lift_whole_milk_other_vegetables"]
    meta["charts"] = [path.name for path in chart_paths]

    sections = {
        "verification": verification,
        "mode_comparison": mode_comparison,
        "changed": changed,
        "tables": tables,
        "graph_summary": graph_summary,
        "build": build,
        "pairs": pairs,
        "recommendations": all_recommendations,
        "benchmark": benchmark,
        "matrix": matrix,
        "overview": overview,
        "chart_paths": chart_paths,
        "focus": focus,
    }
    (evidence / "analysis_results.md").write_text(_report_text(meta, prepared, sections), encoding="utf-8")
    return {
        "metadata": meta,
        "verification": verification,
        "passed": passed,
        "output_dirs": {"evidence": evidence, "exports": config.exports_dir, "charts": config.charts_dir},
    }


def _report_text(meta: dict[str, Any], prepared: PreparedDataset | None, s: dict[str, Any]) -> str:
    """Build analysis_results.md from the values computed in this run."""
    focus = s["focus"]
    recommendations: pd.DataFrame = s["recommendations"]

    def recommendations_for(sort_by: str) -> pd.DataFrame:
        if recommendations.empty or not focus:
            return pd.DataFrame()
        return recommendations[
            (recommendations.selected_item == focus) & (recommendations.sort_by == sort_by)
        ]

    csv_mode = meta["data_source"] == DATA_SOURCE_CSV
    source_text = (
        f"the CSV file `{meta['source_name']}` imported in **{meta['duplicate_mode']}** mode"
        if csv_mode
        else f"a read-only copy of the database `{meta['source_name']}` "
        f"(stored duplicate mode: {meta['duplicate_mode']})"
    )
    tables = s["tables"]
    matrix: pd.DataFrame = s["matrix"]
    build = s["build"]
    lines = [
        "# Real Data Analysis Results",
        "",
        f"Generated by `python tools/generate_evidence.py` on {meta['generated_at']} "
        f"(Python {meta['python']}, {meta['platform']}).",
        "",
        f"**Data state.** All values below come from ONE temporary evidence database built from {source_text}. "
        f"Source SHA-256: `{meta['source_sha256']}`; data_version: {meta['data_version']}. "
        "The application database `database/supermarket.db` was not opened or changed. "
        "Full details: `evidence/evidence_metadata.json`.",
        "",
    ]
    if csv_mode:
        lines += [
            "## 1. Independently Calculated Dataset Baseline",
            "",
            "The column `independent_baseline` was recalculated directly from the teacher's CSV by "
            "`tools/independent_baseline.py` (plain Python `csv`, `collections` and `itertools`; it does not use "
            "the system's code). `computed_by_system` comes from the system's pandas/SQLite/NetworkX pipeline. "
            "The rows after `matrix shape` are internal consistency checks of the evidence database "
            "(their expected value is computed by a second, different route).",
            "",
        ]
    else:
        lines += [
            "## 1. Consistency checks",
            "",
            "A database snapshot (for example after CRUD edits) no longer matches the original CSV, so no CSV "
            "baseline is compared. The checks below verify that the outputs agree with each other.",
            "",
        ]
    lines += [
        markdown_table(s["verification"], 40),
        "",
        f"All checks passed: **{meta['verification_passed']}**.",
        "",
    ]
    if meta["not_generated"]:
        lines += ["### Outputs not generated for this data state", ""]
        lines += [f"- {entry['output']}: {entry['reason']}" for entry in meta["not_generated"]]
        lines += [""]
    if prepared is not None:
        report = prepared.result.report
        lines += [
            f"## 2. Cleaning report ({meta['duplicate_mode']} mode)",
            "",
            markdown_table(prepared.result.report_frame(), 40),
            "",
            "### Duplicate-mode comparison",
            "",
            markdown_table(s["mode_comparison"]),
            "",
            f"{report['records_name_standardised']} records had their item name changed by standardisation "
            f"({report['unique_items_before_standardisation']} distinct raw spellings -> "
            f"{report['unique_items_after_standardisation']} items). Changed spellings:",
            "",
            markdown_table(s["changed"]),
            "",
        ]
    lines += [
        "## 3. Overview statistics",
        "",
        markdown_table(tables["overview_statistics"], 20),
        "",
        "## 4. Item popularity (Top 10)",
        "",
        markdown_table(tables["item_popularity"], 10),
        "",
        "### Least frequently purchased items",
        "",
        markdown_table(tables["least_frequent_items"], 10),
        "",
        "## 5. Member activity (Top 10 by baskets)",
        "",
        markdown_table(tables["member_activity_top20"], 10),
        "",
        "## 6. Time-based analysis",
        "",
        "### Yearly comparison",
        "",
        markdown_table(tables["yearly_comparison"]),
        "",
        "### Monthly activity",
        "",
        markdown_table(tables["monthly_activity"], 30),
        "",
        "## 7. Basket size",
        "",
        markdown_table(tables["basket_size_distribution"], 20),
        "",
        "### Largest baskets",
        "",
        markdown_table(tables["largest_baskets"]),
        "",
        "## 8. Repeat purchases",
        "",
        markdown_table(tables["repeat_purchase_summary"]),
        "",
        markdown_table(tables["repeat_purchases_top20"], 10),
        "",
        "## 9. Item co-occurrence graph",
        "",
        markdown_table(pd.DataFrame([s["graph_summary"]])),
        "",
        f"Graph build on this run: SQL load {build.load_seconds * 1000:.1f} ms, construction "
        f"{build.build_seconds * 1000:.1f} ms, {build.pair_operations:,} pair updates "
        f"(sum of k_i(k_i-1)/2) from {build.basket_item_rows:,} basket-item rows.",
        "",
        "### Most common item pairs",
        "",
        markdown_table(s["pairs"], 20),
        "",
    ]
    if focus:
        lines += [
            f"### Recommendations for '{focus}' (the most purchased item in this data state)",
            "",
            "Customers whose baskets contained this item also bought... (sorted by co-occurrence count)",
            "",
            markdown_table(recommendations_for("cooccurrence")),
            "",
            "Sorted by lift with a minimum co-occurrence of 20 baskets:",
            "",
            markdown_table(recommendations_for("lift")),
            "",
            "Reading lift: lift > 1 means the two items appear together more often than expected if they were "
            "independent (positive association); lift = 1 means exactly as often as independence predicts; "
            "lift < 1 means less often than independence predicts. A very common item can have a high "
            "co-occurrence count with another common item and still a lift below 1. These figures describe "
            "historical association only, not cause and effect. The minimum co-occurrence protects against "
            "unstable, misleadingly high lift values from pairs seen in only a few baskets.",
            "",
        ]
    lines += [
        "### Graph construction benchmark (best of several runs per size, this computer)",
        "",
        markdown_table(s["benchmark"]),
        "",
        "## 10. AI-ready binary matrix",
        "",
        f"Shape: {matrix.shape[0]:,} baskets x {matrix.shape[1]} items; number of 1s: {int(matrix.values.sum()):,} "
        f"(basket-item rows: {s['overview']['basket_item_rows']:,}); values present: "
        f"{sorted(int(v) for v in pd.unique(matrix.values.ravel()))}; density "
        f"{(matrix.values.mean() * 100 if matrix.size else 0):.3f}%.",
        "",
        "## 11. Charts",
        "",
        *[f"- `charts/{path.name}`" for path in s["chart_paths"]],
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--mode", choices=DUPLICATE_MODES, default="preserve", help="duplicate mode for the CSV"
    )
    parser.add_argument(
        "--csv", type=Path, default=None, help="CSV file (default: default_csv in config.json)"
    )
    parser.add_argument(
        "--database", type=Path, default=None, help="use a read-only copy of this database instead of the CSV"
    )
    parser.add_argument(
        "--output-dir", type=Path, default=None, help="folder for exports/, charts/, evidence/"
    )
    parser.add_argument("--config", type=Path, default=PROJECT_ROOT / "config.json")
    args = parser.parse_args(argv)

    summary = generate_evidence(
        AppConfig.load(args.config),
        duplicate_mode=args.mode,
        source_csv=args.csv,
        database_snapshot=args.database,
        output_root=args.output_dir,
    )
    print(summary["verification"].to_string(index=False))
    keys = ("data_source", "source_name", "duplicate_mode", "data_version", "verification_passed")
    print(json.dumps({key: summary["metadata"][key] for key in keys}, indent=2))
    print(f"Evidence written to {summary['output_dirs']['evidence']}")
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
