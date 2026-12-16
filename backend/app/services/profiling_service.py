"""DuckDB-powered dataset version profiling and quality orchestration service."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import ConflictError, NotFoundError
from app.models.dataset_profile import DatasetProfile
from app.models.dataset_version import DatasetVersion
from app.models.enums import (
    DatasetStatus,
    ProfileStatus,
    VersionLifecycleStatus,
    VersionProcessingStatus,
)
from app.repositories.dataset_repository import DatasetRepository
from app.repositories.profiling_repository import ProfilingRepository
from app.services.permission_service import ActorIdentity, ProjectPermission
from app.services.quality_service import MAX_ISSUE_EXAMPLES, evaluate_quality_issues
from app.services.scoping_service import resolve_project_access
from app.storage.base import StorageBackend
from app.utils.duckdb_helpers import (
    duckdb_connection,
    materialized_storage_file,
    quote_ident,
    quote_literal,
    to_json_scalar,
    truncate_example,
)

logger = logging.getLogger(__name__)

_MAX_TOP_VALUES = 10
_LOW_CARDINALITY_DISTRIBUTION_LIMIT = 25
_BATCH_COLUMNS_PER_SCAN = 40
_NULL_LIKE_TEXT_LITERALS = ("null", "n/a", "na", "none", "nan")
_NUMERIC_STORAGE_TYPES = frozenset(
    {"BIGINT", "INTEGER", "SMALLINT", "TINYINT", "HUGEINT", "DOUBLE", "FLOAT", "DECIMAL"}
)


def _is_varchar_type(duck_type: str) -> bool:
    upper = duck_type.upper()
    return upper.startswith("VARCHAR") or upper == "TEXT"


def _is_numeric_duck_type(duck_type: str) -> bool:
    base = duck_type.upper().split("(")[0]
    return base in _NUMERIC_STORAGE_TYPES


def _is_temporal_duck_type(duck_type: str) -> bool:
    upper = duck_type.upper()
    return upper in ("DATE", "TIMESTAMP") or upper.startswith("TIMESTAMP")


def _safe_pct(num: int, denom: int) -> float:
    if denom <= 0:
        return 0.0
    return round((num / denom) * 100.0, 2)


def _compute_dataset_level_metrics(
    conn: duckdb.DuckDBPyConnection,
    parquet_path: Path,
    col_names: list[str],
    col_duck_types: dict[str, str],
) -> tuple[int, int, int, int]:
    """Return (total_rows, empty_rows, distinct_rows, duplicate_row_groups)."""
    pq_arg = str(parquet_path)
    total_row = conn.execute("SELECT COUNT(*) FROM read_parquet(?)", [pq_arg]).fetchone()
    total_rows = int(total_row[0]) if total_row else 0
    if total_rows == 0 or not col_names:
        return total_rows, 0, 0, 0

    empty_predicates: list[str] = []
    for name in col_names:
        q = quote_ident(name)
        if _is_varchar_type(col_duck_types[name]):
            empty_predicates.append(f"({q} IS NULL OR TRIM({q}) = '')")
        else:
            empty_predicates.append(f"({q} IS NULL)")
    empty_expr = " AND ".join(empty_predicates)
    empty_row = conn.execute(
        f"SELECT COALESCE(SUM(CASE WHEN {empty_expr} THEN 1 ELSE 0 END), 0) "  # noqa: S608
        "FROM read_parquet(?)",
        [pq_arg],
    ).fetchone()
    empty_rows = int(empty_row[0]) if empty_row else 0

    quoted_cols = ", ".join(quote_ident(name) for name in col_names)
    distinct_row = conn.execute(
        f"SELECT COUNT(*) FROM (SELECT DISTINCT {quoted_cols} FROM read_parquet(?)) AS d",  # noqa: S608
        [pq_arg],
    ).fetchone()
    distinct_rows = int(distinct_row[0]) if distinct_row else 0

    dup_groups_row = conn.execute(
        f"SELECT COUNT(*) FROM (SELECT 1 FROM read_parquet(?) "  # noqa: S608
        f"GROUP BY {quoted_cols} HAVING COUNT(*) > 1) AS dg",
        [pq_arg],
    ).fetchone()
    duplicate_row_groups = int(dup_groups_row[0]) if dup_groups_row else 0

    return total_rows, empty_rows, distinct_rows, duplicate_row_groups


def _fetch_batched_column_aggregates(
    conn: duckdb.DuckDBPyConnection,
    parquet_path: Path,
    col_specs: list[dict[str, Any]],
    col_duck_types: dict[str, str],
) -> dict[str, dict[str, Any]]:
    """Compute core column aggregates in batched single-pass scans over Parquet."""
    pq_arg = str(parquet_path)
    results: dict[str, dict[str, Any]] = {}
    null_literals_sql = ", ".join(quote_literal(tok) for tok in _NULL_LIKE_TEXT_LITERALS)

    for start in range(0, len(col_specs), _BATCH_COLUMNS_PER_SCAN):
        batch = col_specs[start : start + _BATCH_COLUMNS_PER_SCAN]
        select_exprs: list[str] = []
        alias_map: list[tuple[str, list[tuple[str, str]]]] = []

        for idx, spec in enumerate(batch):
            name = str(spec["name"])
            q = quote_ident(name)
            duck_type = col_duck_types[name]
            inferred_type = str(spec.get("inferred_type", "TEXT"))
            is_id = bool(spec.get("is_identifier_like", False))
            prefix = f"c{idx}"
            fields: list[tuple[str, str]] = []

            exprs = [
                (f"{prefix}_non_null", f"COUNT({q})", "non_null_count"),
                (f"{prefix}_distinct", f"COUNT(DISTINCT {q})", "distinct_count"),
            ]

            if _is_varchar_type(duck_type):
                exprs.extend(
                    [
                        (
                            f"{prefix}_empty_str",
                            f"COALESCE(SUM(CASE WHEN {q} = '' THEN 1 ELSE 0 END), 0)",
                            "empty_string_count",
                        ),
                        (
                            f"{prefix}_ws_only",
                            f"COALESCE(SUM(CASE WHEN {q} IS NOT NULL AND {q} <> '' "
                            f"AND TRIM({q}) = '' THEN 1 ELSE 0 END), 0)",
                            "whitespace_only_count",
                        ),
                        (
                            f"{prefix}_lead_trail",
                            f"COALESCE(SUM(CASE WHEN {q} IS NOT NULL AND TRIM({q}) <> '' "
                            f"AND {q} <> TRIM({q}) THEN 1 ELSE 0 END), 0)",
                            "leading_trailing_whitespace_count",
                        ),
                        (
                            f"{prefix}_null_like",
                            f"COALESCE(SUM(CASE WHEN LOWER(TRIM({q})) IN ({null_literals_sql}) "
                            f"AND TRIM({q}) <> '' THEN 1 ELSE 0 END), 0)",
                            "null_like_token_count",
                        ),
                        (
                            f"{prefix}_min_len",
                            f"MIN(CASE WHEN {q} IS NOT NULL THEN LENGTH({q}) END)",
                            "min_length",
                        ),
                        (
                            f"{prefix}_max_len",
                            f"MAX(CASE WHEN {q} IS NOT NULL THEN LENGTH({q}) END)",
                            "max_length",
                        ),
                        (
                            f"{prefix}_avg_len",
                            f"AVG(CASE WHEN {q} IS NOT NULL THEN LENGTH({q}) END)",
                            "avg_length",
                        ),
                        (
                            f"{prefix}_long_txt",
                            f"COALESCE(SUM(CASE WHEN LENGTH({q}) > 500 THEN 1 ELSE 0 END), 0)",
                            "long_text_count",
                        ),
                    ]
                )
            else:
                exprs.extend(
                    [
                        (
                            f"{prefix}_min_len",
                            f"MIN(CASE WHEN {q} IS NOT NULL THEN LENGTH(CAST({q} AS VARCHAR)) END)",
                            "min_length",
                        ),
                        (
                            f"{prefix}_max_len",
                            f"MAX(CASE WHEN {q} IS NOT NULL THEN LENGTH(CAST({q} AS VARCHAR)) END)",
                            "max_length",
                        ),
                    ]
                )

            if (
                inferred_type in ("INTEGER", "DECIMAL")
                and not is_id
                and _is_numeric_duck_type(duck_type)
            ):
                fin = f"{q} IS NOT NULL AND isfinite(CAST({q} AS DOUBLE))"
                exprs.extend(
                    [
                        (f"{prefix}_min", f"MIN(CASE WHEN {fin} THEN {q} END)", "min"),
                        (f"{prefix}_max", f"MAX(CASE WHEN {fin} THEN {q} END)", "max"),
                        (
                            f"{prefix}_mean",
                            f"AVG(CASE WHEN {fin} THEN CAST({q} AS DOUBLE) END)",
                            "mean",
                        ),
                        (
                            f"{prefix}_std",
                            f"STDDEV_SAMP(CASE WHEN {fin} THEN CAST({q} AS DOUBLE) END)",
                            "stddev",
                        ),
                        (
                            f"{prefix}_sum",
                            f"SUM(CASE WHEN {fin} THEN CAST({q} AS DOUBLE) END)",
                            "sum",
                        ),
                        (
                            f"{prefix}_nonfin",
                            f"COALESCE(SUM(CASE WHEN {q} IS NOT NULL AND "
                            f"NOT isfinite(CAST({q} AS DOUBLE)) THEN 1 ELSE 0 END), 0)",
                            "non_finite_count",
                        ),
                        (
                            f"{prefix}_zeros",
                            f"COALESCE(SUM(CASE WHEN {fin} AND {q} = 0 THEN 1 ELSE 0 END), 0)",
                            "zero_count",
                        ),
                        (
                            f"{prefix}_negs",
                            f"COALESCE(SUM(CASE WHEN {fin} AND {q} < 0 THEN 1 ELSE 0 END), 0)",
                            "negative_count",
                        ),
                    ]
                )
            elif inferred_type in ("DATE", "DATETIME") and _is_temporal_duck_type(duck_type):
                exprs.extend(
                    [
                        (f"{prefix}_min", f"MIN({q})", "min"),
                        (f"{prefix}_max", f"MAX({q})", "max"),
                    ]
                )
            elif inferred_type == "BOOLEAN" and duck_type.upper() == "BOOLEAN":
                exprs.extend(
                    [
                        (
                            f"{prefix}_true",
                            f"COALESCE(SUM(CASE WHEN {q} IS TRUE THEN 1 ELSE 0 END), 0)",
                            "true_count",
                        ),
                        (
                            f"{prefix}_false",
                            f"COALESCE(SUM(CASE WHEN {q} IS FALSE THEN 1 ELSE 0 END), 0)",
                            "false_count",
                        ),
                    ]
                )

            for sql_alias, sql_expr, metric_key in exprs:
                select_exprs.append(f"{sql_expr} AS {quote_ident(sql_alias)}")
                fields.append((sql_alias, metric_key))
            alias_map.append((name, fields))

        query = f"SELECT {', '.join(select_exprs)} FROM read_parquet(?)"  # noqa: S608
        row = conn.execute(query, [pq_arg]).fetchone()
        if row is None:
            continue

        offset = 0
        for col_name, fields in alias_map:
            col_metrics: dict[str, Any] = {}
            for _sql_alias, metric_key in fields:
                col_metrics[metric_key] = row[offset]
                offset += 1
            results[col_name] = col_metrics

    return results


def _compute_numeric_quantiles_and_outliers(
    conn: duckdb.DuckDBPyConnection,
    parquet_path: Path,
    col_name: str,
    col_metrics: dict[str, Any],
) -> None:
    """Populate median, percentiles, IQR, and 1.5*IQR outlier stats for numeric columns."""
    q = quote_ident(col_name)
    pq_arg = str(parquet_path)
    fin = f"{q} IS NOT NULL AND isfinite(CAST({q} AS DOUBLE))"
    row = conn.execute(
        f"SELECT "  # noqa: S608
        f"MEDIAN(CAST({q} AS DOUBLE)), "
        f"QUANTILE_CONT(CAST({q} AS DOUBLE), 0.25), "
        f"QUANTILE_CONT(CAST({q} AS DOUBLE), 0.75), "
        f"QUANTILE_CONT(CAST({q} AS DOUBLE), 0.05), "
        f"QUANTILE_CONT(CAST({q} AS DOUBLE), 0.95), "
        f"COUNT(*) "
        f"FROM read_parquet(?) WHERE {fin}",
        [pq_arg],
    ).fetchone()
    if row is None or int(row[5] or 0) == 0:
        return

    median_v, q25_v, q75_v, p05_v, p95_v, finite_count = row
    q25_f = to_json_scalar(q25_v)
    q75_f = to_json_scalar(q75_v)
    col_metrics["median"] = to_json_scalar(median_v)
    col_metrics["q25"] = q25_f
    col_metrics["q75"] = q75_f
    col_metrics["p05"] = to_json_scalar(p05_v)
    col_metrics["p95"] = to_json_scalar(p95_v)

    if q25_f is not None and q75_f is not None and int(finite_count) >= 4:
        iqr = round(float(q75_f) - float(q25_f), 6)
        col_metrics["iqr"] = iqr
        if iqr > 0:
            lower = float(q25_f) - 1.5 * iqr
            upper = float(q75_f) + 1.5 * iqr
            out_row = conn.execute(
                f"SELECT COUNT(*) FROM read_parquet(?) "  # noqa: S608
                f"WHERE {fin} AND (CAST({q} AS DOUBLE) < ? OR CAST({q} AS DOUBLE) > ?)",
                [pq_arg, lower, upper],
            ).fetchone()
            out_count = int(out_row[0]) if out_row else 0
            col_metrics["outlier_count"] = out_count
            if out_count > 0:
                ex_rows = conn.execute(
                    f"SELECT {q} FROM read_parquet(?) "  # noqa: S608
                    f"WHERE {fin} AND (CAST({q} AS DOUBLE) < ? OR CAST({q} AS DOUBLE) > ?) "
                    f"LIMIT {MAX_ISSUE_EXAMPLES}",
                    [pq_arg, lower, upper],
                ).fetchall()
                col_metrics["outlier_examples"] = [truncate_example(r[0]) for r in ex_rows]


def _inspect_varchar_validity_and_patterns(
    conn: duckdb.DuckDBPyConnection,
    parquet_path: Path,
    col_name: str,
    inferred_type: str,
    date_format: str | None,
    schema_notes: list[str],
    col_metrics: dict[str, Any],
    non_null_count: int,
) -> None:
    """Detect type conversion failures, mixed-type ratios, and optional email/URL patterns."""
    q = quote_ident(col_name)
    pq_arg = str(parquet_path)
    non_blank = f"{q} IS NOT NULL AND TRIM({q}) <> ''"

    # 1. Whitespace examples if leading/trailing whitespace exists
    if int(col_metrics.get("leading_trailing_whitespace_count", 0)) > 0:
        ws_ex = conn.execute(
            f"SELECT {q} FROM read_parquet(?) "  # noqa: S608
            f"WHERE {q} IS NOT NULL AND TRIM({q}) <> '' AND {q} <> TRIM({q}) "
            f"LIMIT {MAX_ISSUE_EXAMPLES}",
            [pq_arg],
        ).fetchall()
        col_metrics["whitespace_examples"] = [truncate_example(repr(r[0])) for r in ws_ex]

    # 2. Type validity / conversion checks for VARCHAR-stored columns
    if inferred_type in ("INTEGER", "DECIMAL"):
        target_sql = "BIGINT" if inferred_type == "INTEGER" else "DOUBLE"
        fail_pred = f"{non_blank} AND TRY_CAST(TRIM({q}) AS {target_sql}) IS NULL"
        fail_row = conn.execute(
            f"SELECT COUNT(*) FROM read_parquet(?) WHERE {fail_pred}",  # noqa: S608
            [pq_arg],
        ).fetchone()
        fail_count = int(fail_row[0]) if fail_row else 0
        col_metrics["type_conversion_failures"] = fail_count
        if fail_count > 0:
            ex_rows = conn.execute(
                f"SELECT DISTINCT {q} FROM read_parquet(?) WHERE {fail_pred} "  # noqa: S608
                f"LIMIT {MAX_ISSUE_EXAMPLES}",
                [pq_arg],
            ).fetchall()
            col_metrics["type_failure_examples"] = [truncate_example(r[0]) for r in ex_rows]
    elif inferred_type in ("DATE", "DATETIME"):
        target_sql = "DATE" if inferred_type == "DATE" else "TIMESTAMP"
        if date_format and inferred_type == "DATE":
            parse_expr = f"TRY_STRPTIME(TRIM({q}), {quote_literal(date_format)})"
        else:
            parse_expr = f"TRY_CAST(TRIM({q}) AS {target_sql})"
        fail_pred = f"{non_blank} AND {parse_expr} IS NULL"
        fail_row = conn.execute(
            f"SELECT COUNT(*) FROM read_parquet(?) WHERE {fail_pred}",  # noqa: S608
            [pq_arg],
        ).fetchone()
        fail_count = int(fail_row[0]) if fail_row else 0
        col_metrics["type_conversion_failures"] = fail_count
        if fail_count > 0:
            ex_rows = conn.execute(
                f"SELECT DISTINCT {q} FROM read_parquet(?) WHERE {fail_pred} "  # noqa: S608
                f"LIMIT {MAX_ISSUE_EXAMPLES}",
                [pq_arg],
            ).fetchall()
            col_metrics["type_failure_examples"] = [truncate_example(r[0]) for r in ex_rows]
    elif inferred_type == "BOOLEAN":
        bool_set = "('true', 'false', 'yes', 'no', 't', 'f', 'y', 'n', '0', '1')"
        fail_pred = f"{non_blank} AND LOWER(TRIM({q})) NOT IN {bool_set}"
        fail_row = conn.execute(
            f"SELECT COUNT(*) FROM read_parquet(?) WHERE {fail_pred}",  # noqa: S608
            [pq_arg],
        ).fetchone()
        fail_count = int(fail_row[0]) if fail_row else 0
        col_metrics["type_conversion_failures"] = fail_count
        if fail_count > 0:
            ex_rows = conn.execute(
                f"SELECT DISTINCT {q} FROM read_parquet(?) WHERE {fail_pred} "  # noqa: S608
                f"LIMIT {MAX_ISSUE_EXAMPLES}",
                [pq_arg],
            ).fetchall()
            col_metrics["type_failure_examples"] = [truncate_example(r[0]) for r in ex_rows]
    elif inferred_type == "TEXT" and not col_metrics.get("is_identifier_like", False):
        # Detect mixed numeric/non-numeric tokens inside TEXT columns
        counts_row = conn.execute(
            f"SELECT "  # noqa: S608
            f"COALESCE(SUM(CASE WHEN {non_blank} THEN 1 ELSE 0 END), 0), "
            f"COALESCE(SUM(CASE WHEN {non_blank} AND TRY_CAST(TRIM({q}) AS DOUBLE) IS NOT NULL "
            f"AND isfinite(TRY_CAST(TRIM({q}) AS DOUBLE)) THEN 1 ELSE 0 END), 0) "
            f"FROM read_parquet(?)",
            [pq_arg],
        ).fetchone()
        nb_total = int(counts_row[0]) if counts_row else 0
        num_like = int(counts_row[1]) if counts_row else 0
        has_mixed_note = any("Mixed data types" in note for note in schema_notes)
        if nb_total > 0 and ((0 < num_like < nb_total) or has_mixed_note):
            minority = min(num_like, nb_total - num_like)
            if (num_like / nb_total >= 0.25 and minority > 0) or has_mixed_note:
                col_metrics["mixed_type_detected"] = True
                col_metrics["mixed_minority_count"] = minority or 1
                ex_rows = conn.execute(
                    f"SELECT DISTINCT {q} FROM read_parquet(?) "  # noqa: S608
                    f"WHERE {non_blank} AND TRY_CAST(TRIM({q}) AS DOUBLE) IS NULL "
                    f"LIMIT {MAX_ISSUE_EXAMPLES}",
                    [pq_arg],
                ).fetchall()
                col_metrics["mixed_examples"] = [truncate_example(r[0]) for r in ex_rows]

    # 3. Optional generic email-like and URL-like pattern checks (name-hinted only)
    lower_name = col_name.lower()
    email_re = "'^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$'"
    if "email" in lower_name and non_null_count > 0:
        row = conn.execute(
            f"SELECT "  # noqa: S608
            f"COALESCE(SUM(CASE WHEN {non_blank} AND CONTAINS(TRIM({q}), '@') "
            f"THEN 1 ELSE 0 END), 0), "
            f"COALESCE(SUM(CASE WHEN {non_blank} AND NOT regexp_matches(TRIM({q}), {email_re}) "
            f"THEN 1 ELSE 0 END), 0), "
            f"COALESCE(SUM(CASE WHEN {non_blank} THEN 1 ELSE 0 END), 0) "
            f"FROM read_parquet(?)",
            [pq_arg],
        ).fetchone()
        at_count, bad_email_count, nb_count = int(row[0]), int(row[1]), int(row[2])
        if nb_count > 0 and (at_count / nb_count) >= 0.5 and bad_email_count > 0:
            col_metrics["malformed_email_count"] = bad_email_count
            ex_rows = conn.execute(
                f"SELECT DISTINCT {q} FROM read_parquet(?) "  # noqa: S608
                f"WHERE {non_blank} AND NOT regexp_matches(TRIM({q}), {email_re}) "
                f"LIMIT {MAX_ISSUE_EXAMPLES}",
                [pq_arg],
            ).fetchall()
            col_metrics["malformed_email_examples"] = [truncate_example(r[0]) for r in ex_rows]

    url_re = "'^https?://[^\\s]+\\.[^\\s]+'"
    if any(tok in lower_name for tok in ("url", "website", "homepage")) and non_null_count > 0:
        row = conn.execute(
            f"SELECT "  # noqa: S608
            f"COALESCE(SUM(CASE WHEN {non_blank} "
            f"AND regexp_matches(LOWER(TRIM({q})), '^https?://') THEN 1 ELSE 0 END), 0), "
            f"COALESCE(SUM(CASE WHEN {non_blank} "
            f"AND NOT regexp_matches(LOWER(TRIM({q})), {url_re}) THEN 1 ELSE 0 END), 0), "
            f"COALESCE(SUM(CASE WHEN {non_blank} THEN 1 ELSE 0 END), 0) "
            f"FROM read_parquet(?)",
            [pq_arg],
        ).fetchone()
        http_count, bad_url_count, nb_count = int(row[0]), int(row[1]), int(row[2])
        if nb_count > 0 and (http_count / nb_count) >= 0.5 and bad_url_count > 0:
            col_metrics["malformed_url_count"] = bad_url_count
            ex_rows = conn.execute(
                f"SELECT DISTINCT {q} FROM read_parquet(?) "  # noqa: S608
                f"WHERE {non_blank} AND NOT regexp_matches(LOWER(TRIM({q})), {url_re}) "
                f"LIMIT {MAX_ISSUE_EXAMPLES}",
                [pq_arg],
            ).fetchall()
            col_metrics["malformed_url_examples"] = [truncate_example(r[0]) for r in ex_rows]


def _fetch_frequency_stats(
    conn: duckdb.DuckDBPyConnection,
    parquet_path: Path,
    col_name: str,
    non_null_count: int,
    distinct_count: int,
    is_identifier_like: bool,
) -> tuple[list[dict[str, Any]], dict[str, int] | None, list[str]]:
    """Return bounded top_values, optional low-cardinality distribution, and duplicate examples."""
    if non_null_count == 0:
        return [], None, []

    q = quote_ident(col_name)
    pq_arg = str(parquet_path)

    top_rows = conn.execute(
        f"SELECT {q} AS val, COUNT(*) AS cnt FROM read_parquet(?) "  # noqa: S608
        f"WHERE {q} IS NOT NULL GROUP BY {q} ORDER BY cnt DESC, val ASC "
        f"LIMIT {_LOW_CARDINALITY_DISTRIBUTION_LIMIT}",
        [pq_arg],
    ).fetchall()

    top_values = [
        {
            "value": truncate_example(r[0], max_len=120),
            "count": int(r[1]),
            "percentage": _safe_pct(int(r[1]), non_null_count),
        }
        for r in top_rows[:_MAX_TOP_VALUES]
    ]

    distribution: dict[str, int] | None = None
    if 0 < distinct_count <= _LOW_CARDINALITY_DISTRIBUTION_LIMIT:
        distribution = {truncate_example(r[0], max_len=80): int(r[1]) for r in top_rows}

    dup_examples: list[str] = []
    if is_identifier_like and non_null_count > distinct_count:
        dup_rows = conn.execute(
            f"SELECT {q} FROM read_parquet(?) WHERE {q} IS NOT NULL "  # noqa: S608
            f"GROUP BY {q} HAVING COUNT(*) > 1 ORDER BY COUNT(*) DESC "
            f"LIMIT {MAX_ISSUE_EXAMPLES}",
            [pq_arg],
        ).fetchall()
        dup_examples = [truncate_example(r[0]) for r in dup_rows]

    return top_values, distribution, dup_examples


def _compute_full_profile(
    parquet_path: Path,
    version: DatasetVersion,
    analytical_size_bytes: int,
    temp_dir: Path,
) -> dict[str, Any]:
    """Execute bounded DuckDB profiling and quality checks against a Parquet snapshot."""
    schema_cols = (version.schema_metadata or {}).get("columns", [])
    schema_by_name = {str(item["name"]): item for item in schema_cols if "name" in item}

    with duckdb_connection(temp_dir) as conn:
        describe_rows = conn.execute(
            "DESCRIBE SELECT * FROM read_parquet(?)",
            [str(parquet_path)],
        ).fetchall()
        col_names = [str(r[0]) for r in describe_rows]
        col_duck_types = {str(r[0]): str(r[1]) for r in describe_rows}

        col_specs: list[dict[str, Any]] = []
        for col_name in col_names:
            spec = dict(schema_by_name.get(col_name, {}))
            spec.setdefault("name", col_name)
            spec.setdefault("inferred_type", "TEXT")
            spec.setdefault("is_identifier_like", False)
            spec.setdefault("notes", [])
            col_specs.append(spec)

        total_rows, empty_rows, distinct_rows, duplicate_row_groups = (
            _compute_dataset_level_metrics(conn, parquet_path, col_names, col_duck_types)
        )
        duplicate_rows = max(0, total_rows - distinct_rows)

        batched_metrics = _fetch_batched_column_aggregates(
            conn, parquet_path, col_specs, col_duck_types
        )

        column_profiles: list[dict[str, Any]] = []
        column_type_counts: dict[str, int] = {}
        total_missing_cells = 0

        for spec in col_specs:
            col_name = str(spec["name"])
            inferred_type = str(spec["inferred_type"])
            is_id = bool(spec.get("is_identifier_like", False))
            duck_type = col_duck_types[col_name]
            date_format = spec.get("date_format")
            schema_notes = [str(n) for n in spec.get("notes", [])]

            column_type_counts[inferred_type] = column_type_counts.get(inferred_type, 0) + 1

            raw_metrics = dict(batched_metrics.get(col_name, {}))
            non_null_count = int(raw_metrics.get("non_null_count", 0))
            null_count = max(0, total_rows - non_null_count)
            total_missing_cells += null_count
            distinct_count = int(raw_metrics.get("distinct_count", 0))
            dup_value_count = max(0, non_null_count - distinct_count)

            if (
                inferred_type in ("INTEGER", "DECIMAL")
                and not is_id
                and _is_numeric_duck_type(duck_type)
            ):
                _compute_numeric_quantiles_and_outliers(conn, parquet_path, col_name, raw_metrics)

            if _is_varchar_type(duck_type):
                _inspect_varchar_validity_and_patterns(
                    conn,
                    parquet_path,
                    col_name,
                    inferred_type,
                    str(date_format) if date_format else None,
                    schema_notes,
                    raw_metrics,
                    non_null_count,
                )

            top_values, distribution, dup_examples = _fetch_frequency_stats(
                conn, parquet_path, col_name, non_null_count, distinct_count, is_id
            )

            profile_entry: dict[str, Any] = {
                "column_name": col_name,
                "inferred_type": inferred_type,
                "storage_type": duck_type,
                "is_identifier_like": is_id,
                "total_count": total_rows,
                "non_null_count": non_null_count,
                "null_count": null_count,
                "missing_percentage": _safe_pct(null_count, total_rows),
                "distinct_count": distinct_count,
                "unique_percentage": _safe_pct(distinct_count, non_null_count),
                "duplicate_value_count": dup_value_count,
                "has_duplicate_values": dup_value_count > 0,
                "min": to_json_scalar(raw_metrics.get("min")),
                "max": to_json_scalar(raw_metrics.get("max")),
                "mean": to_json_scalar(raw_metrics.get("mean")) if not is_id else None,
                "median": to_json_scalar(raw_metrics.get("median")) if not is_id else None,
                "stddev": to_json_scalar(raw_metrics.get("stddev")) if not is_id else None,
                "sum": to_json_scalar(raw_metrics.get("sum")) if not is_id else None,
                "q25": to_json_scalar(raw_metrics.get("q25")) if not is_id else None,
                "q75": to_json_scalar(raw_metrics.get("q75")) if not is_id else None,
                "p05": to_json_scalar(raw_metrics.get("p05")) if not is_id else None,
                "p95": to_json_scalar(raw_metrics.get("p95")) if not is_id else None,
                "iqr": to_json_scalar(raw_metrics.get("iqr")) if not is_id else None,
                "zero_count": raw_metrics.get("zero_count"),
                "negative_count": raw_metrics.get("negative_count"),
                "non_finite_count": int(raw_metrics.get("non_finite_count", 0)),
                "true_count": raw_metrics.get("true_count"),
                "false_count": raw_metrics.get("false_count"),
                "min_length": to_json_scalar(raw_metrics.get("min_length")),
                "max_length": to_json_scalar(raw_metrics.get("max_length")),
                "avg_length": (
                    round(float(raw_metrics["avg_length"]), 2)
                    if raw_metrics.get("avg_length") is not None
                    else None
                ),
                "empty_string_count": int(raw_metrics.get("empty_string_count", 0)),
                "whitespace_only_count": int(raw_metrics.get("whitespace_only_count", 0)),
                "leading_trailing_whitespace_count": int(
                    raw_metrics.get("leading_trailing_whitespace_count", 0)
                ),
                "null_like_token_count": int(raw_metrics.get("null_like_token_count", 0)),
                "long_text_count": int(raw_metrics.get("long_text_count", 0)),
                "type_conversion_failures": int(raw_metrics.get("type_conversion_failures", 0)),
                "outlier_count": int(raw_metrics.get("outlier_count", 0)),
                "top_values": top_values,
                "frequency_distribution": distribution,
                # Diagnostic helper fields used by quality_service
                "whitespace_examples": raw_metrics.get("whitespace_examples", []),
                "duplicate_examples": dup_examples,
                "type_failure_examples": raw_metrics.get("type_failure_examples", []),
                "mixed_type_detected": bool(raw_metrics.get("mixed_type_detected", False)),
                "mixed_minority_count": int(raw_metrics.get("mixed_minority_count", 0)),
                "mixed_examples": raw_metrics.get("mixed_examples", []),
                "malformed_email_count": int(raw_metrics.get("malformed_email_count", 0)),
                "malformed_email_examples": raw_metrics.get("malformed_email_examples", []),
                "malformed_url_count": int(raw_metrics.get("malformed_url_count", 0)),
                "malformed_url_examples": raw_metrics.get("malformed_url_examples", []),
                "outlier_examples": raw_metrics.get("outlier_examples", []),
            }
            column_profiles.append(profile_entry)

    quality_issues = evaluate_quality_issues(
        total_rows=total_rows,
        empty_rows=empty_rows,
        duplicate_rows=duplicate_rows,
        duplicate_row_groups=duplicate_row_groups,
        column_profiles=column_profiles,
    )

    # Strip internal example helper arrays from stored column_profiles to keep JSON clean
    for col_entry in column_profiles:
        for helper_key in (
            "whitespace_examples",
            "duplicate_examples",
            "type_failure_examples",
            "mixed_minority_count",
            "mixed_examples",
            "malformed_email_count",
            "malformed_email_examples",
            "malformed_url_count",
            "malformed_url_examples",
            "outlier_examples",
        ):
            col_entry.pop(helper_key, None)

    total_columns = len(col_names)
    total_cells = total_rows * total_columns
    missing_pct = _safe_pct(total_missing_cells, total_cells)
    cols_with_issues = len(
        {str(issue["column_name"]) for issue in quality_issues if issue.get("column_name")}
    )

    return {
        "total_rows": total_rows,
        "total_columns": total_columns,
        "missing_cells": total_missing_cells,
        "missing_percentage": missing_pct,
        "empty_rows": empty_rows,
        "duplicate_rows": duplicate_rows,
        "duplicate_row_groups": duplicate_row_groups,
        "distinct_rows": distinct_rows,
        "dataset_size_bytes": int(version.file_size),
        "analytical_size_bytes": analytical_size_bytes,
        "column_type_counts": column_type_counts,
        "columns_with_issues": cols_with_issues,
        "issue_count": len(quality_issues),
        "column_profiles": column_profiles,
        "quality_issues": quality_issues,
    }


def _resolve_completed_version(
    db: Session,
    actor: ActorIdentity,
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    permission: ProjectPermission,
) -> DatasetVersion:
    dataset = DatasetRepository.get_dataset_by_id(db, dataset_id)
    if dataset is None:
        raise NotFoundError("Dataset not found.")

    resolve_project_access(
        db,
        actor,
        dataset.project_id,
        expected_workspace_id=dataset.workspace_id,
        permission=permission,
    )

    version = DatasetRepository.get_version_in_dataset(
        db,
        workspace_id=dataset.workspace_id,
        project_id=dataset.project_id,
        dataset_id=dataset.id,
        version_id=version_id,
    )
    if version is None:
        raise NotFoundError("Dataset version not found in this dataset.")
    if version.processing_status != VersionProcessingStatus.COMPLETED:
        raise ConflictError("Dataset version has not completed processing.")
    if not version.analytical_storage_key:
        raise ConflictError("Dataset version has no analytical Parquet representation.")
    return version


class ProfilingService:
    """Synchronous bounded-memory profiling and quality validation orchestration."""

    @staticmethod
    def run_profile(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID,
        *,
        force: bool = False,
    ) -> DatasetProfile:
        version = _resolve_completed_version(
            db,
            actor,
            dataset_id,
            version_id,
            ProjectPermission.UPLOAD_DATASET,
        )
        if version.dataset.status != DatasetStatus.ACTIVE:
            raise ConflictError(
                "Archived datasets cannot run new profiling jobs.",
                details={"code": "DATASET_ARCHIVED"},
            )
        if version.lifecycle_status == VersionLifecycleStatus.ARCHIVED:
            raise ConflictError(
                "Archived dataset versions cannot run new profiling jobs.",
                details={"code": "VERSION_NOT_ELIGIBLE"},
            )

        existing = ProfilingRepository.get_profile_by_version(
            db,
            workspace_id=version.workspace_id,
            project_id=version.project_id,
            dataset_id=version.dataset_id,
            version_id=version.id,
        )
        if existing is not None:
            if existing.status == ProfileStatus.PROCESSING:
                raise ConflictError("Profiling is already in progress for this dataset version.")
            if existing.status == ProfileStatus.COMPLETED and not force:
                return existing

        started_at = datetime.now(UTC)
        profile = existing or DatasetProfile(
            workspace_id=version.workspace_id,
            project_id=version.project_id,
            dataset_id=version.dataset_id,
            dataset_version_id=version.id,
            status=ProfileStatus.PROCESSING,
            created_by=actor.user_id,
        )
        profile.status = ProfileStatus.PROCESSING
        profile.started_at = started_at
        profile.error_code = None
        profile.error_message = None

        if existing is None:
            ProfilingRepository.create_profile(db, profile)
        db.commit()
        db.refresh(profile)

        try:
            storage_meta = storage.get_metadata(version.analytical_storage_key or "")
            with materialized_storage_file(
                storage,
                version.analytical_storage_key or "",
                settings.CSV_TEMP_DIR,
            ) as parquet_path:
                metrics = _compute_full_profile(
                    parquet_path,
                    version,
                    storage_meta.size_bytes,
                    settings.CSV_TEMP_DIR,
                )

            profile.status = ProfileStatus.COMPLETED
            profile.total_rows = metrics["total_rows"]
            profile.total_columns = metrics["total_columns"]
            profile.missing_cells = metrics["missing_cells"]
            profile.missing_percentage = metrics["missing_percentage"]
            profile.empty_rows = metrics["empty_rows"]
            profile.duplicate_rows = metrics["duplicate_rows"]
            profile.duplicate_row_groups = metrics["duplicate_row_groups"]
            profile.distinct_rows = metrics["distinct_rows"]
            profile.dataset_size_bytes = metrics["dataset_size_bytes"]
            profile.analytical_size_bytes = metrics["analytical_size_bytes"]
            profile.column_type_counts = metrics["column_type_counts"]
            profile.columns_with_issues = metrics["columns_with_issues"]
            profile.issue_count = metrics["issue_count"]
            profile.column_profiles = metrics["column_profiles"]
            profile.quality_issues = metrics["quality_issues"]
            profile.completed_at = datetime.now(UTC)
            db.commit()
            db.refresh(profile)
            return profile
        except Exception as exc:
            logger.exception("Profiling failed for version %s", version.id)
            profile.status = ProfileStatus.FAILED
            profile.error_code = "PROFILING_FAILED"
            profile.error_message = str(exc)[:500]
            profile.completed_at = datetime.now(UTC)
            db.commit()
            raise

    @staticmethod
    def get_profile(
        db: Session,
        actor: ActorIdentity,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID,
    ) -> DatasetProfile:
        version = _resolve_completed_version(
            db,
            actor,
            dataset_id,
            version_id,
            ProjectPermission.INSPECT_DATA,
        )
        profile = ProfilingRepository.get_profile_by_version(
            db,
            workspace_id=version.workspace_id,
            project_id=version.project_id,
            dataset_id=version.dataset_id,
            version_id=version.id,
        )
        if profile is None or profile.status != ProfileStatus.COMPLETED:
            raise NotFoundError(
                "No completed profile found for this dataset version; run POST /profile first."
            )
        return profile

    @staticmethod
    def get_quality_issues(
        db: Session,
        actor: ActorIdentity,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID,
        *,
        severity: str | None = None,
        category: str | None = None,
        column_name: str | None = None,
        issue_code: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[DatasetProfile, list[dict[str, Any]], int]:
        profile = ProfilingService.get_profile(db, actor, dataset_id, version_id)
        filtered = list(profile.quality_issues or [])

        if severity is not None:
            filtered = [i for i in filtered if i.get("severity") == severity]
        if category is not None:
            filtered = [i for i in filtered if i.get("category") == category]
        if column_name is not None:
            filtered = [i for i in filtered if i.get("column_name") == column_name]
        if issue_code is not None:
            filtered = [i for i in filtered if i.get("issue_code") == issue_code]

        total = len(filtered)
        return profile, filtered[offset : offset + limit], total

    @staticmethod
    def get_column_profile(
        db: Session,
        actor: ActorIdentity,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID,
        column_name: str,
    ) -> dict[str, Any]:
        profile = ProfilingService.get_profile(db, actor, dataset_id, version_id)
        for col in profile.column_profiles or []:
            if col.get("column_name") == column_name:
                return col
        raise NotFoundError(f"Column '{column_name}' not found in dataset profile.")
