"""Deterministic, non-destructive DuckDB cleaning preview and persistence engine."""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.models.dataset_cleaning_run import DatasetCleaningRun
from app.models.dataset_version import DatasetVersion
from app.models.enums import (
    CleaningRunStatus,
    DatasetStatus,
    ProjectRole,
    VersionLifecycleStatus,
    VersionProcessingStatus,
)
from app.repositories.dataset_repository import DatasetRepository
from app.repositories.profiling_repository import ProfilingRepository
from app.schemas.cleaning import (
    CastColumnTypeOp,
    CleaningOperation,
    CleaningRequest,
    DropEmptyColumnsOp,
    EmptyToNullOp,
    HandleOutliersOp,
    NormalizeCaseOp,
    NormalizeNullTokensOp,
    NormalizeWhitespaceOp,
    RemoveDuplicatesOp,
    RemoveEmptyRowsOp,
    TrimWhitespaceOp,
)
from app.services.permission_service import ActorIdentity, ProjectPermission
from app.services.quality_service import MAX_ISSUE_EXAMPLES
from app.services.scoping_service import resolve_project_access
from app.storage.base import StorageBackend, build_tenant_storage_key
from app.utils.duckdb_helpers import (
    duckdb_connection,
    materialized_storage_file,
    quote_ident,
    quote_literal,
    to_json_scalar,
    truncate_example,
    validate_columns_exist,
)

logger = logging.getLogger(__name__)

_PREVIEW_SAMPLE_LIMIT = 20
_ROW_ID_COL = "__analytics_internal_row_id__"
_NUMERIC_TYPES = frozenset(
    {"BIGINT", "INTEGER", "SMALLINT", "TINYINT", "HUGEINT", "DOUBLE", "FLOAT", "DECIMAL"}
)
_STRING_BOOL_TRUE = "('true', 't', 'yes', 'y', '1')"
_STRING_BOOL_FALSE = "('false', 'f', 'no', 'n', '0')"


def _is_varchar(duck_type: str) -> bool:
    upper = duck_type.upper()
    return upper.startswith("VARCHAR") or upper == "TEXT"


def _is_numeric(duck_type: str) -> bool:
    base = duck_type.upper().split("(")[0]
    return base in _NUMERIC_TYPES


def _canonical_config_hash(operations: list[CleaningOperation]) -> tuple[dict[str, Any], str]:
    payload = {"operations": [op.model_dump(mode="json") for op in operations]}
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return payload, hashlib.sha256(encoded).hexdigest()


def _count_rows_and_nulls(
    conn: duckdb.DuckDBPyConnection,
    table_name: str,
    columns: list[str],
) -> tuple[int, int]:
    t_ident = quote_ident(table_name)
    if not columns:
        row = conn.execute(f"SELECT COUNT(*) FROM {t_ident}").fetchone()  # noqa: S608
        return (int(row[0]) if row else 0), 0
    null_terms = " + ".join(
        f"SUM(CASE WHEN {quote_ident(col)} IS NULL THEN 1 ELSE 0 END)" for col in columns
    )
    row = conn.execute(
        f"SELECT COUNT(*), COALESCE({null_terms}, 0) FROM {t_ident}"  # noqa: S608
    ).fetchone()
    if row is None:
        return 0, 0
    return int(row[0]), int(row[1])


def _count_modified_cells(
    conn: duckdb.DuckDBPyConnection,
    prev_table: str,
    next_table: str,
    columns: list[str],
) -> int:
    if not columns:
        return 0
    p_id = quote_ident(prev_table)
    n_id = quote_ident(next_table)
    rid = quote_ident(_ROW_ID_COL)
    diff_terms = " + ".join(
        f"SUM(CASE WHEN p.{quote_ident(c)} IS DISTINCT FROM n.{quote_ident(c)} THEN 1 ELSE 0 END)"
        for c in columns
    )
    row = conn.execute(
        f"SELECT COALESCE({diff_terms}, 0) "  # noqa: S608
        f"FROM {p_id} AS p INNER JOIN {n_id} AS n ON p.{rid} = n.{rid}"
    ).fetchone()
    return int(row[0]) if row else 0


def _resolve_string_target_columns(
    requested: list[str] | None,
    current_cols: list[str],
    current_types: dict[str, str],
    op_name: str,
) -> list[str]:
    if requested is not None:
        validate_columns_exist(requested, current_cols)
        non_str = [col for col in requested if not _is_varchar(current_types[col])]
        if non_str:
            raise ValidationError(
                f"Operation '{op_name}' requires string/text columns; non-text column(s): "
                + ", ".join(non_str),
                details={"code": "INCOMPATIBLE_COLUMN_TYPE", "columns": non_str},
            )
        return list(dict.fromkeys(requested))
    return [col for col in current_cols if _is_varchar(current_types[col])]


def _build_cast_sql_and_validity(
    col: str,
    duck_type: str,
    op: CastColumnTypeOp,
) -> tuple[str, str, str]:
    """Return (cast_expr, fail_predicate, new_duck_type) for cast_column_type."""
    q = quote_ident(col)
    if _is_varchar(duck_type):
        clean_str = f"NULLIF(TRIM({q}), '')"
        non_null_src = f"{q} IS NOT NULL AND TRIM({q}) <> ''"
    else:
        clean_str = f"NULLIF(TRIM(CAST({q} AS VARCHAR)), '')"
        non_null_src = f"{q} IS NOT NULL"

    target = op.target_type
    if target == "TEXT":
        return f"CAST({q} AS VARCHAR)", "FALSE", "VARCHAR"

    if target == "INTEGER":
        if _is_numeric(duck_type) and duck_type.upper() in (
            "BIGINT",
            "INTEGER",
            "SMALLINT",
            "TINYINT",
            "HUGEINT",
        ):
            return f"CAST({q} AS BIGINT)", "FALSE", "BIGINT"
        # Require exact integer syntax so '1.5' is not silently rounded to 2.
        is_int_str = f"regexp_matches(TRIM(CAST({q} AS VARCHAR)), '^[+-]?[0-9]+$')"
        expr = (
            f"CASE WHEN {is_int_str} THEN TRY_CAST(TRIM(CAST({q} AS VARCHAR)) AS BIGINT) "
            f"ELSE NULL END"
        )
        fail_pred = f"{non_null_src} AND ({expr}) IS NULL"
        return expr, fail_pred, "BIGINT"

    if target == "DECIMAL":
        expr = f"TRY_CAST({clean_str} AS DOUBLE)"
        fail_pred = f"{non_null_src} AND ({expr} IS NULL OR NOT isfinite({expr}))"
        return expr, fail_pred, "DOUBLE"

    if target == "BOOLEAN":
        if duck_type.upper() == "BOOLEAN":
            return q, "FALSE", "BOOLEAN"
        lowered = f"LOWER(TRIM(CAST({q} AS VARCHAR)))"
        expr = (
            f"CASE WHEN {lowered} IN {_STRING_BOOL_TRUE} THEN TRUE "
            f"WHEN {lowered} IN {_STRING_BOOL_FALSE} THEN FALSE ELSE NULL END"
        )
        fail_pred = f"{non_null_src} AND ({expr}) IS NULL"
        return expr, fail_pred, "BOOLEAN"

    if target == "DATE":
        if duck_type.upper() == "DATE" and op.date_format is None:
            return q, "FALSE", "DATE"
        if op.date_format:
            expr = f"CAST(TRY_STRPTIME({clean_str}, {quote_literal(op.date_format)}) AS DATE)"
        else:
            expr = f"TRY_CAST({clean_str} AS DATE)"
        fail_pred = f"{non_null_src} AND ({expr}) IS NULL"
        return expr, fail_pred, "DATE"

    # DATETIME
    if duck_type.upper().startswith("TIMESTAMP") and op.date_format is None:
        return q, "FALSE", "TIMESTAMP"
    if op.date_format:
        expr = f"TRY_STRPTIME({clean_str}, {quote_literal(op.date_format)})"
    else:
        expr = f"TRY_CAST({clean_str} AS TIMESTAMP)"
    fail_pred = f"{non_null_src} AND ({expr}) IS NULL"
    return expr, fail_pred, "TIMESTAMP"


def _duck_to_inferred_type(duck_type: str, original_inferred: str | None = None) -> str:
    upper = duck_type.upper()
    if upper in ("BIGINT", "INTEGER", "SMALLINT", "TINYINT", "HUGEINT"):
        return "INTEGER"
    if upper in ("DOUBLE", "FLOAT", "DECIMAL"):
        return "DECIMAL"
    if upper == "BOOLEAN":
        return "BOOLEAN"
    if upper == "DATE":
        return "DATE"
    if upper.startswith("TIMESTAMP"):
        return "DATETIME"
    if original_inferred in ("TEXT", "UNKNOWN"):
        return original_inferred
    return "TEXT"


def _execute_cleaning_pipeline(
    parquet_path: Path,
    version: DatasetVersion,
    operations: list[CleaningOperation],
    temp_dir: Path,
    *,
    output_parquet_path: Path | None = None,
) -> dict[str, Any]:
    """Execute ordered cleaning operations in DuckDB without mutating source artifacts."""
    source_schema_cols = (version.schema_metadata or {}).get("columns", [])
    source_inferred_map = {
        str(c["name"]): str(c.get("inferred_type", "TEXT"))
        for c in source_schema_cols
        if "name" in c
    }
    source_id_map = {
        str(c["name"]): bool(c.get("is_identifier_like", False))
        for c in source_schema_cols
        if "name" in c
    }

    with duckdb_connection(temp_dir) as conn:
        describe_rows = conn.execute(
            "DESCRIBE SELECT * FROM read_parquet(?)",
            [str(parquet_path)],
        ).fetchall()
        current_cols = [str(r[0]) for r in describe_rows]
        current_types = {str(r[0]): str(r[1]) for r in describe_rows}
        current_inferred = {
            col: source_inferred_map.get(col, _duck_to_inferred_type(current_types[col]))
            for col in current_cols
        }
        current_is_id = {col: source_id_map.get(col, False) for col in current_cols}

        current_table = "clean_step_0"
        conn.execute(
            f"CREATE TEMP TABLE {quote_ident(current_table)} AS "  # noqa: S608
            f"SELECT ROW_NUMBER() OVER () AS {quote_ident(_ROW_ID_COL)}, * FROM read_parquet(?)",
            [str(parquet_path)],
        )

        before_rows, _before_nulls = _count_rows_and_nulls(conn, current_table, current_cols)
        before_columns = len(current_cols)

        total_cells_modified = 0
        total_nulls_added = 0
        total_nulls_removed = 0
        total_duplicates_removed = 0
        conversion_failures: list[dict[str, Any]] = []
        per_op_results: list[dict[str, Any]] = []
        warnings: list[str] = []
        errors: list[str] = []
        safe_to_apply = True

        for step_idx, op in enumerate(operations, start=1):
            next_table = f"clean_step_{step_idx}"
            rows_before, nulls_before = _count_rows_and_nulls(conn, current_table, current_cols)
            cols_before = len(current_cols)
            step_notes: list[str] = []
            step_cells_modified = 0
            step_rows_removed = 0
            step_cols_removed = 0
            step_cols_added = 0
            step_outliers_affected = 0

            if isinstance(
                op,
                TrimWhitespaceOp
                | NormalizeWhitespaceOp
                | EmptyToNullOp
                | NormalizeNullTokensOp
                | NormalizeCaseOp,
            ):
                target_cols = _resolve_string_target_columns(
                    op.columns if hasattr(op, "columns") else None,
                    current_cols,
                    current_types,
                    op.op,
                )
                if not target_cols:
                    step_notes.append("No string columns matched operation; table unchanged.")
                    conn.execute(
                        f"CREATE TEMP TABLE {quote_ident(next_table)} AS "  # noqa: S608
                        f"SELECT * FROM {quote_ident(current_table)}"
                    )
                else:
                    target_set = set(target_cols)
                    select_parts = [quote_ident(_ROW_ID_COL)]
                    for col in current_cols:
                        q = quote_ident(col)
                        if col not in target_set:
                            select_parts.append(q)
                            continue
                        if isinstance(op, TrimWhitespaceOp):
                            expr = f"TRIM({q})"
                        elif isinstance(op, NormalizeWhitespaceOp):
                            expr = f"TRIM(regexp_replace({q}, '\\s+', ' ', 'g'))"
                        elif isinstance(op, EmptyToNullOp):
                            expr = (
                                f"CASE WHEN {q} IS NOT NULL AND TRIM({q}) = '' "
                                f"THEN NULL ELSE {q} END"
                            )
                        elif isinstance(op, NormalizeNullTokensOp):
                            if op.case_sensitive:
                                tok_sql = ", ".join(quote_literal(t.strip()) for t in op.tokens)
                                expr = (
                                    f"CASE WHEN {q} IS NOT NULL AND TRIM({q}) IN ({tok_sql}) "
                                    f"THEN NULL ELSE {q} END"
                                )
                            else:
                                tok_sql = ", ".join(
                                    quote_literal(t.strip().lower()) for t in op.tokens
                                )
                                expr = (
                                    f"CASE WHEN {q} IS NOT NULL "
                                    f"AND LOWER(TRIM({q})) IN ({tok_sql}) THEN NULL ELSE {q} END"
                                )
                        else:  # NormalizeCaseOp
                            if op.case_mode == "lower":
                                expr = f"LOWER({q})"
                            elif op.case_mode == "upper":
                                expr = f"UPPER({q})"
                            else:
                                cap = "concat(upper(substr(w, 1, 1)), substr(w, 2))"
                                word_cap = f"CASE WHEN length(w) > 0 THEN {cap} ELSE w END"
                                expr = (
                                    f"CASE WHEN {q} IS NULL OR TRIM({q}) = '' THEN {q} ELSE "
                                    f"array_to_string(list_transform("
                                    f"string_split(lower(trim({q})), ' '), "
                                    f"lambda w: {word_cap}), ' ') "
                                    f"END"
                                )
                        select_parts.append(f"{expr} AS {q}")

                    conn.execute(
                        f"CREATE TEMP TABLE {quote_ident(next_table)} AS "  # noqa: S608
                        f"SELECT {', '.join(select_parts)} FROM {quote_ident(current_table)}"
                    )
                    step_cells_modified = _count_modified_cells(
                        conn, current_table, next_table, target_cols
                    )

            elif isinstance(op, RemoveDuplicatesOp):
                if op.subset_columns is not None:
                    validate_columns_exist(op.subset_columns, current_cols)
                    part_cols = list(dict.fromkeys(op.subset_columns))
                else:
                    part_cols = list(current_cols)
                if not part_cols:
                    raise ValidationError("No columns available for duplicate evaluation.")
                part_sql = ", ".join(quote_ident(c) for c in part_cols)
                order_dir = "ASC" if op.keep == "first" else "DESC"
                rid = quote_ident(_ROW_ID_COL)
                conn.execute(
                    f"CREATE TEMP TABLE {quote_ident(next_table)} AS "  # noqa: S608
                    f"SELECT * EXCLUDE (__dedup_rn) FROM ("
                    f"SELECT *, ROW_NUMBER() OVER (PARTITION BY {part_sql} "
                    f"ORDER BY {rid} {order_dir}) AS __dedup_rn "
                    f"FROM {quote_ident(current_table)}) AS d "
                    f"WHERE __dedup_rn = 1 ORDER BY {rid} ASC"
                )

            elif isinstance(op, RemoveEmptyRowsOp):
                if not current_cols:
                    conn.execute(
                        f"CREATE TEMP TABLE {quote_ident(next_table)} AS "  # noqa: S608
                        f"SELECT * FROM {quote_ident(current_table)}"
                    )
                else:
                    empty_preds = [
                        f"({quote_ident(c)} IS NULL OR TRIM({quote_ident(c)}) = '')"
                        if _is_varchar(current_types[c])
                        else f"({quote_ident(c)} IS NULL)"
                        for c in current_cols
                    ]
                    conn.execute(
                        f"CREATE TEMP TABLE {quote_ident(next_table)} AS "  # noqa: S608
                        f"SELECT * FROM {quote_ident(current_table)} "
                        f"WHERE NOT ({' AND '.join(empty_preds)})"
                    )

            elif isinstance(op, DropEmptyColumnsOp):
                validate_columns_exist(op.columns, current_cols)
                drop_cols = list(dict.fromkeys(op.columns))
                for col in drop_cols:
                    q = quote_ident(col)
                    if _is_varchar(current_types[col]):
                        pop_cond = f"{q} IS NOT NULL AND TRIM({q}) <> ''"
                    else:
                        pop_cond = f"{q} IS NOT NULL"
                    pop_row = conn.execute(
                        f"SELECT COUNT(*) FROM {quote_ident(current_table)} WHERE {pop_cond}"  # noqa: S608
                    ).fetchone()
                    pop_count = int(pop_row[0]) if pop_row else 0
                    if pop_count > 0:
                        raise ValidationError(
                            f"Column '{col}' contains {pop_count} non-empty value(s) and cannot "
                            "be dropped by 'drop_empty_columns'.",
                            details={"code": "NON_EMPTY_COLUMN_DROP_REJECTED", "column": col},
                        )

                remaining_cols = [c for c in current_cols if c not in set(drop_cols)]
                if not remaining_cols:
                    raise ValidationError(
                        "Cannot drop every remaining column from the dataset.",
                        details={"code": "CANNOT_DROP_ALL_COLUMNS"},
                    )
                excl_sql = ", ".join(quote_ident(c) for c in drop_cols)
                conn.execute(
                    f"CREATE TEMP TABLE {quote_ident(next_table)} AS "  # noqa: S608
                    f"SELECT * EXCLUDE ({excl_sql}) FROM {quote_ident(current_table)}"
                )
                for col in drop_cols:
                    current_types.pop(col, None)
                    current_inferred.pop(col, None)
                    current_is_id.pop(col, None)
                current_cols = remaining_cols
                step_cols_removed = len(drop_cols)

            elif isinstance(op, CastColumnTypeOp):
                validate_columns_exist([op.column], current_cols)
                col = op.column
                cast_expr, fail_pred, new_duck_type = _build_cast_sql_and_validity(
                    col, current_types[col], op
                )
                fail_row = conn.execute(
                    f"SELECT COUNT(*) FROM {quote_ident(current_table)} WHERE {fail_pred}"  # noqa: S608
                ).fetchone()
                fail_count = int(fail_row[0]) if fail_row else 0

                if fail_count > 0:
                    ex_rows = conn.execute(
                        f"SELECT DISTINCT {quote_ident(col)} FROM {quote_ident(current_table)} "  # noqa: S608
                        f"WHERE {fail_pred} LIMIT {MAX_ISSUE_EXAMPLES}"
                    ).fetchall()
                    examples = [truncate_example(r[0]) for r in ex_rows]
                    preserved_orig = op.mode == "safe"
                    conversion_failures.append(
                        {
                            "column": col,
                            "target_type": op.target_type,
                            "mode": op.mode,
                            "failed_count": fail_count,
                            "preserved_original": preserved_orig,
                            "examples": examples,
                        }
                    )
                    if op.mode == "strict":
                        safe_to_apply = False
                        err_msg = (
                            f"Strict cast of column '{col}' to {op.target_type} failed on "
                            f"{fail_count} value(s)."
                        )
                        errors.append(err_msg)
                        step_notes.append(err_msg)
                    else:
                        warn_msg = (
                            f"Preserved original values in column '{col}' because {fail_count} "
                            f"value(s) failed safe conversion to {op.target_type}."
                        )
                        warnings.append(warn_msg)
                        step_notes.append(warn_msg)

                    conn.execute(
                        f"CREATE TEMP TABLE {quote_ident(next_table)} AS "  # noqa: S608
                        f"SELECT * FROM {quote_ident(current_table)}"
                    )
                else:
                    select_parts = [quote_ident(_ROW_ID_COL)]
                    for c_name in current_cols:
                        if c_name == col:
                            select_parts.append(f"{cast_expr} AS {quote_ident(col)}")
                        else:
                            select_parts.append(quote_ident(c_name))
                    conn.execute(
                        f"CREATE TEMP TABLE {quote_ident(next_table)} AS "  # noqa: S608
                        f"SELECT {', '.join(select_parts)} FROM {quote_ident(current_table)}"
                    )
                    current_types[col] = new_duck_type
                    current_inferred[col] = op.target_type
                    current_is_id[col] = False
                    step_cells_modified = _count_modified_cells(
                        conn, current_table, next_table, [col]
                    )

            elif isinstance(op, HandleOutliersOp):
                validate_columns_exist([op.column], current_cols)
                col = op.column
                if current_is_id.get(col, False) or not _is_numeric(current_types[col]):
                    raise ValidationError(
                        f"Outlier handling requires a non-identifier numeric column; '{col}' has "
                        f"type '{current_types[col]}'.",
                        details={"code": "INCOMPATIBLE_COLUMN_TYPE", "column": col},
                    )
                q = quote_ident(col)
                fin = f"{q} IS NOT NULL AND isfinite(CAST({q} AS DOUBLE))"
                stats_row = conn.execute(
                    f"SELECT COUNT(*), "  # noqa: S608
                    f"QUANTILE_CONT(CAST({q} AS DOUBLE), 0.25), "
                    f"QUANTILE_CONT(CAST({q} AS DOUBLE), 0.75) "
                    f"FROM {quote_ident(current_table)} WHERE {fin}"
                ).fetchone()
                fin_count = int(stats_row[0]) if stats_row else 0
                if fin_count < 4 or stats_row[1] is None or stats_row[2] is None:
                    step_notes.append(
                        f"Skipped IQR outlier {op.action} on '{col}' (fewer than 4 numeric values)."
                    )
                    conn.execute(
                        f"CREATE TEMP TABLE {quote_ident(next_table)} AS "  # noqa: S608
                        f"SELECT * FROM {quote_ident(current_table)}"
                    )
                else:
                    q25 = float(stats_row[1])
                    q75 = float(stats_row[2])
                    iqr = q75 - q25
                    lower = q25 - op.iqr_multiplier * iqr
                    upper = q75 + op.iqr_multiplier * iqr
                    out_cond = f"{fin} AND (CAST({q} AS DOUBLE) < ? OR CAST({q} AS DOUBLE) > ?)"
                    out_count_row = conn.execute(
                        f"SELECT COUNT(*) FROM {quote_ident(current_table)} WHERE {out_cond}",  # noqa: S608
                        [lower, upper],
                    ).fetchone()
                    step_outliers_affected = int(out_count_row[0]) if out_count_row else 0

                    if op.action == "flag":
                        flag_col = op.flag_column_name or f"{col}_is_outlier"
                        if flag_col in current_cols or flag_col == _ROW_ID_COL:
                            raise ValidationError(
                                f"Outlier flag column '{flag_col}' collides with an existing "
                                "column.",
                                details={"code": "COLUMN_NAME_COLLISION", "column": flag_col},
                            )
                        flag_expr = (
                            f"CASE WHEN {fin} AND (CAST({q} AS DOUBLE) < ? "
                            f"OR CAST({q} AS DOUBLE) > ?) THEN TRUE ELSE FALSE END"
                        )
                        conn.execute(
                            f"CREATE TEMP TABLE {quote_ident(next_table)} AS "  # noqa: S608
                            f"SELECT *, {flag_expr} AS {quote_ident(flag_col)} "
                            f"FROM {quote_ident(current_table)}",
                            [lower, upper],
                        )
                        current_cols.append(flag_col)
                        current_types[flag_col] = "BOOLEAN"
                        current_inferred[flag_col] = "BOOLEAN"
                        current_is_id[flag_col] = False
                        step_cols_added = 1
                        step_notes.append(
                            f"Flagged {step_outliers_affected} outlier(s) in '{flag_col}' "
                            f"(IQR bounds [{round(lower, 4)}, {round(upper, 4)}])."
                        )
                    elif op.action == "clip":
                        select_parts = [quote_ident(_ROW_ID_COL)]
                        params: list[float] = []
                        for c_name in current_cols:
                            if c_name == col:
                                clip_expr = (
                                    f"CASE WHEN {fin} AND CAST({q} AS DOUBLE) < ? THEN ? "
                                    f"WHEN {fin} AND CAST({q} AS DOUBLE) > ? THEN ? "
                                    f"ELSE CAST({q} AS DOUBLE) END"
                                )
                                select_parts.append(f"{clip_expr} AS {q}")
                                params.extend([lower, lower, upper, upper])
                            else:
                                select_parts.append(quote_ident(c_name))
                        conn.execute(
                            f"CREATE TEMP TABLE {quote_ident(next_table)} AS "  # noqa: S608
                            f"SELECT {', '.join(select_parts)} FROM {quote_ident(current_table)}",
                            params,
                        )
                        current_types[col] = "DOUBLE"
                        current_inferred[col] = "DECIMAL"
                        step_cells_modified = step_outliers_affected
                        step_notes.append(
                            f"Clipped {step_outliers_affected} outlier(s) in '{col}' to "
                            f"[{round(lower, 4)}, {round(upper, 4)}]."
                        )
                    else:  # remove
                        conn.execute(
                            f"CREATE TEMP TABLE {quote_ident(next_table)} AS "  # noqa: S608
                            f"SELECT * FROM {quote_ident(current_table)} "
                            f"WHERE NOT ({out_cond})",
                            [lower, upper],
                        )
                        step_notes.append(
                            f"Removed {step_outliers_affected} outlier row(s) on '{col}'."
                        )

            rows_after, nulls_after = _count_rows_and_nulls(conn, next_table, current_cols)
            cols_after = len(current_cols)
            step_rows_removed = max(0, rows_before - rows_after)

            # Note: drop_empty_columns changes column count, so null count delta is measured
            # across surviving rows/columns when column count did not change.
            if cols_before == cols_after:
                step_nulls_added = max(0, nulls_after - nulls_before)
                step_nulls_removed = max(0, nulls_before - nulls_after)
            else:
                step_nulls_added = 0
                step_nulls_removed = 0

            if isinstance(op, RemoveDuplicatesOp):
                total_duplicates_removed += step_rows_removed

            total_cells_modified += step_cells_modified
            total_nulls_added += step_nulls_added
            total_nulls_removed += step_nulls_removed

            per_op_results.append(
                {
                    "step_index": step_idx,
                    "op": op.op,
                    "rows_before": rows_before,
                    "rows_after": rows_after,
                    "columns_before": cols_before,
                    "columns_after": cols_after,
                    "cells_modified": step_cells_modified,
                    "rows_removed": step_rows_removed,
                    "columns_removed": step_cols_removed,
                    "columns_added": step_cols_added,
                    "nulls_added": step_nulls_added,
                    "nulls_removed": step_nulls_removed,
                    "outliers_affected": step_outliers_affected,
                    "notes": step_notes,
                }
            )

            conn.execute(f"DROP TABLE IF EXISTS {quote_ident(current_table)}")
            current_table = next_table

        after_rows, _ = _count_rows_and_nulls(conn, current_table, current_cols)
        after_columns = len(current_cols)

        output_schema = [
            {
                "name": col,
                "inferred_type": current_inferred.get(col, "TEXT"),
                "storage_type": current_types.get(col, "VARCHAR"),
                "is_identifier_like": current_is_id.get(col, False),
            }
            for col in current_cols
        ]

        sample_rows: list[dict[str, Any]] = []
        if output_parquet_path is None:
            rid = quote_ident(_ROW_ID_COL)
            cols_sql = ", ".join(quote_ident(c) for c in current_cols)
            raw_samples = conn.execute(
                f"SELECT {cols_sql} FROM {quote_ident(current_table)} "  # noqa: S608
                f"ORDER BY {rid} ASC LIMIT {_PREVIEW_SAMPLE_LIMIT}"
            ).fetchall()
            for r in raw_samples:
                sample_rows.append(
                    {current_cols[idx]: to_json_scalar(r[idx]) for idx in range(len(current_cols))}
                )
        elif safe_to_apply:
            rid = quote_ident(_ROW_ID_COL)
            cols_sql = ", ".join(quote_ident(c) for c in current_cols)
            conn.execute(
                f"COPY (SELECT {cols_sql} FROM {quote_ident(current_table)} ORDER BY {rid} ASC) "  # noqa: S608
                f"TO ? (FORMAT PARQUET, COMPRESSION ZSTD)",
                [str(output_parquet_path)],
            )

        summary = {
            "before_rows": before_rows,
            "after_rows": after_rows,
            "before_columns": before_columns,
            "after_columns": after_columns,
            "rows_removed": max(0, before_rows - after_rows),
            "columns_removed": sum(r["columns_removed"] for r in per_op_results),
            "columns_added": sum(r["columns_added"] for r in per_op_results),
            "cells_modified": total_cells_modified,
            "nulls_added": total_nulls_added,
            "nulls_removed": total_nulls_removed,
            "duplicates_removed": total_duplicates_removed,
            "conversion_failures": conversion_failures,
            "operations": per_op_results,
            "warnings": warnings,
            "errors": errors,
            "safe_to_apply": safe_to_apply,
        }

        return {
            "summary": summary,
            "output_schema": output_schema,
            "sample_rows": sample_rows,
        }


def _resolve_source_version(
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
        raise ConflictError("Source dataset version has not completed processing.")
    if not version.analytical_storage_key:
        raise ConflictError("Source dataset version has no analytical Parquet representation.")
    return version


class CleaningService:
    """Preview, non-destructive execution, and inspection of dataset cleaning pipelines."""

    @staticmethod
    def preview_cleaning(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID,
        request: CleaningRequest,
    ) -> dict[str, Any]:
        version = _resolve_source_version(
            db, actor, dataset_id, version_id, ProjectPermission.CLEAN_DATASET
        )
        with materialized_storage_file(
            storage,
            version.analytical_storage_key or "",
            settings.CSV_TEMP_DIR,
        ) as parquet_path:
            result = _execute_cleaning_pipeline(
                parquet_path,
                version,
                request.operations,
                settings.CSV_TEMP_DIR,
                output_parquet_path=None,
            )
        return {
            "dataset_id": version.dataset_id,
            "source_version_id": version.id,
            "summary": result["summary"],
            "output_schema": result["output_schema"],
            "sample_rows": result["sample_rows"],
        }

    @staticmethod
    def apply_cleaning(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID,
        request: CleaningRequest,
    ) -> DatasetCleaningRun:
        version = _resolve_source_version(
            db, actor, dataset_id, version_id, ProjectPermission.CLEAN_DATASET
        )
        if version.dataset.status != DatasetStatus.ACTIVE:
            raise ConflictError(
                "Archived datasets cannot create new cleaning runs.",
                details={"code": "DATASET_ARCHIVED"},
            )
        if version.lifecycle_status == VersionLifecycleStatus.ARCHIVED:
            raise ConflictError(
                "Archived dataset versions cannot create new cleaning runs.",
                details={"code": "VERSION_NOT_ELIGIBLE"},
            )
        canonical_config, config_hash = _canonical_config_hash(request.operations)

        if request.idempotency_key is not None:
            existing_idem = ProfilingRepository.get_cleaning_run_by_idempotency(
                db,
                workspace_id=version.workspace_id,
                project_id=version.project_id,
                dataset_id=version.dataset_id,
                source_version_id=version.id,
                idempotency_key=request.idempotency_key,
            )
            if existing_idem is not None:
                if existing_idem.config_hash != config_hash:
                    raise ConflictError(
                        "Idempotency key was already used with a different cleaning configuration.",
                        details={"code": "IDEMPOTENCY_KEY_CONFLICT"},
                    )
                if existing_idem.status in (
                    CleaningRunStatus.PENDING,
                    CleaningRunStatus.PROCESSING,
                ):
                    raise ConflictError(
                        "A cleaning run with this idempotency key is already in progress."
                    )
                if existing_idem.status == CleaningRunStatus.COMPLETED:
                    return existing_idem

        active_dup = ProfilingRepository.get_active_cleaning_run_for_config(
            db,
            source_version_id=version.id,
            config_hash=config_hash,
        )
        if active_dup is not None:
            raise ConflictError(
                "A cleaning run with this configuration is already executing on this version.",
                details={"code": "CONCURRENT_CLEANING_RUN", "run_id": str(active_dup.id)},
            )

        run = DatasetCleaningRun(
            id=uuid.uuid4(),
            workspace_id=version.workspace_id,
            project_id=version.project_id,
            dataset_id=version.dataset_id,
            source_version_id=version.id,
            status=CleaningRunStatus.PROCESSING,
            config_hash=config_hash,
            idempotency_key=request.idempotency_key,
            cleaning_config=canonical_config,
            input_row_count=version.row_count,
            input_column_count=version.column_count,
            started_at=datetime.now(UTC),
            created_by=actor.user_id,
        )
        try:
            ProfilingRepository.create_cleaning_run(db, run)
            db.commit()
            db.refresh(run)
        except IntegrityError as exc:
            db.rollback()
            raise ConflictError(
                "Conflicting or concurrent cleaning run detected for this dataset version.",
                details={"code": "CONCURRENT_CLEANING_RUN"},
            ) from exc

        output_temp_parquet = settings.CSV_TEMP_DIR / f"cleaned_{run.id.hex}.parquet"
        persisted_output_key: str | None = None

        try:
            with materialized_storage_file(
                storage,
                version.analytical_storage_key or "",
                settings.CSV_TEMP_DIR,
            ) as source_parquet_path:
                exec_result = _execute_cleaning_pipeline(
                    source_parquet_path,
                    version,
                    request.operations,
                    settings.CSV_TEMP_DIR,
                    output_parquet_path=output_temp_parquet,
                )

            summary = exec_result["summary"]
            if not summary["safe_to_apply"]:
                err_msg = "; ".join(summary["errors"]) or "Cleaning validation failed."
                run.status = CleaningRunStatus.FAILED
                run.cleaning_summary = summary
                run.error_code = "TYPE_CONVERSION_FAILED"
                run.error_message = err_msg
                run.completed_at = datetime.now(UTC)
                db.commit()
                raise ValidationError(
                    err_msg,
                    details={
                        "code": "TYPE_CONVERSION_FAILED",
                        "run_id": str(run.id),
                        "conversion_failures": summary["conversion_failures"],
                    },
                )

            target_key = build_tenant_storage_key(
                str(version.workspace_id),
                str(version.project_id),
                "datasets",
                str(version.dataset_id),
                "versions",
                str(version.id),
                "cleaned",
                str(run.id),
                "cleaned.parquet",
            )

            with output_temp_parquet.open("rb") as pq_stream:
                obj_meta = storage.save_stream(
                    target_key,
                    pq_stream,
                    content_type="application/vnd.apache.parquet",
                    overwrite=False,
                )
            persisted_output_key = target_key

            run.status = CleaningRunStatus.COMPLETED
            run.cleaning_summary = summary
            run.input_row_count = summary["before_rows"]
            run.input_column_count = summary["before_columns"]
            run.output_row_count = summary["after_rows"]
            run.output_column_count = summary["after_columns"]
            run.output_file_size = obj_meta.size_bytes
            run.output_checksum_sha256 = obj_meta.sha256
            run.output_storage_key = target_key
            run.output_schema_metadata = {
                "columns": exec_result["output_schema"],
                "analytical_format": "parquet",
            }
            run.completed_at = datetime.now(UTC)
            db.commit()
            db.refresh(run)
            return run
        except ValidationError as exc:
            if db.in_transaction():
                db.rollback()
            if run.status != CleaningRunStatus.FAILED:
                err_code = (
                    str(exc.details.get("code"))
                    if isinstance(exc.details, dict) and exc.details.get("code")
                    else "CLEANING_VALIDATION_FAILED"
                )
                run.status = CleaningRunStatus.FAILED
                run.error_code = err_code[:64]
                run.error_message = exc.message[:500]
                run.completed_at = datetime.now(UTC)
                db.add(run)
                db.commit()
            raise
        except Exception as exc:
            logger.exception("Cleaning apply failed for run %s", run.id)
            if db.in_transaction():
                db.rollback()
            if persisted_output_key is not None:
                try:
                    storage.delete(persisted_output_key)
                except Exception:
                    logger.warning(
                        "Failed deleting partial cleaned artifact for run %s",
                        run.id,
                    )
            try:
                run.status = CleaningRunStatus.FAILED
                run.error_code = "CLEANING_EXECUTION_FAILED"
                run.error_message = str(exc)[:500]
                run.completed_at = datetime.now(UTC)
                db.add(run)
                db.commit()
            except Exception:
                db.rollback()
            raise
        finally:
            output_temp_parquet.unlink(missing_ok=True)

    @staticmethod
    def list_cleaning_runs(
        db: Session,
        actor: ActorIdentity,
        dataset_id: uuid.UUID,
        *,
        source_version_id: uuid.UUID | None = None,
        status: CleaningRunStatus | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[DatasetCleaningRun], int]:
        dataset = DatasetRepository.get_dataset_by_id(db, dataset_id)
        if dataset is None:
            raise NotFoundError("Dataset not found.")
        context = resolve_project_access(
            db,
            actor,
            dataset.project_id,
            expected_workspace_id=dataset.workspace_id,
            permission=ProjectPermission.INSPECT_DATA,
        )
        completed_only = context.effective_project_role == ProjectRole.VIEWER
        return ProfilingRepository.list_cleaning_runs(
            db,
            workspace_id=dataset.workspace_id,
            project_id=dataset.project_id,
            dataset_id=dataset.id,
            source_version_id=source_version_id,
            status=status,
            completed_only=completed_only,
            limit=limit,
            offset=offset,
        )

    @staticmethod
    def get_cleaning_run(
        db: Session,
        actor: ActorIdentity,
        dataset_id: uuid.UUID,
        run_id: uuid.UUID,
    ) -> DatasetCleaningRun:
        dataset = DatasetRepository.get_dataset_by_id(db, dataset_id)
        if dataset is None:
            raise NotFoundError("Dataset not found.")
        context = resolve_project_access(
            db,
            actor,
            dataset.project_id,
            expected_workspace_id=dataset.workspace_id,
            permission=ProjectPermission.INSPECT_DATA,
        )
        run = ProfilingRepository.get_cleaning_run_by_id(
            db,
            workspace_id=dataset.workspace_id,
            project_id=dataset.project_id,
            dataset_id=dataset.id,
            run_id=run_id,
        )
        if run is None:
            raise NotFoundError("Cleaning run not found for this dataset.")
        if (
            context.effective_project_role == ProjectRole.VIEWER
            and run.status != CleaningRunStatus.COMPLETED
        ):
            raise ForbiddenError("Viewers can inspect completed cleaning runs only.")
        return run

    @staticmethod
    def get_cleaning_run_rows(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dataset_id: uuid.UUID,
        run_id: uuid.UUID,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        run = CleaningService.get_cleaning_run(db, actor, dataset_id, run_id)
        if run.status != CleaningRunStatus.COMPLETED or not run.output_storage_key:
            raise ConflictError("Cleaned data is only available for completed cleaning runs.")

        with materialized_storage_file(
            storage,
            run.output_storage_key,
            settings.CSV_TEMP_DIR,
        ) as pq_path:
            with duckdb_connection(settings.CSV_TEMP_DIR) as conn:
                describe_rows = conn.execute(
                    "DESCRIBE SELECT * FROM read_parquet(?)",
                    [str(pq_path)],
                ).fetchall()
                cols = [str(r[0]) for r in describe_rows]
                raw_rows = conn.execute(
                    "SELECT * FROM read_parquet(?) LIMIT ? OFFSET ?",
                    [str(pq_path), limit, offset],
                ).fetchall()
                rows = [
                    {cols[idx]: to_json_scalar(raw_row[idx]) for idx in range(len(cols))}
                    for raw_row in raw_rows
                ]
        return {
            "run_id": run.id,
            "dataset_id": run.dataset_id,
            "source_version_id": run.source_version_id,
            "total_rows": int(run.output_row_count or 0),
            "limit": limit,
            "offset": offset,
            "columns": cols,
            "rows": rows,
        }
