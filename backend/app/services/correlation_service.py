"""Deterministic Pearson and Spearman correlation engine using DuckDB."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import duckdb

from app.core.config import Settings
from app.core.exceptions import ValidationError
from app.schemas.analytics import CorrelationAnalysisRequest
from app.services.analytics_source import ColumnDescriptor
from app.services.filter_service import compile_filter_group
from app.utils.duckdb_helpers import (
    execute_duckdb_fetchall,
    to_json_scalar,
    validate_columns_exist,
)


def _strength_label(r: float | None) -> str | None:
    if r is None:
        return None
    mag = abs(r)
    if mag >= 0.8:
        return "very_strong"
    if mag >= 0.6:
        return "strong"
    if mag >= 0.4:
        return "moderate"
    if mag >= 0.2:
        return "weak"
    return "negligible"


def run_correlation_analysis(
    conn: duckdb.DuckDBPyConnection,
    parquet_path: Path,
    descriptors: list[ColumnDescriptor],
    by_name: dict[str, ColumnDescriptor],
    request: CorrelationAnalysisRequest,
    settings: Settings,
) -> dict[str, Any]:
    """Compute bounded correlation matrices and pairwise Pearson/Spearman statistics."""
    pq_arg = str(parquet_path)
    timeout = settings.ANALYTICS_QUERY_TIMEOUT_SECONDS
    max_cols = settings.ANALYTICS_MAX_CORRELATION_COLUMNS
    where_sql, filter_params, rule_count = compile_filter_group(request.filters, by_name, settings)
    warnings: list[str] = []

    if request.columns is not None:
        validate_columns_exist(request.columns, by_name.keys())
        col_names = list(dict.fromkeys(request.columns))
        if len(col_names) < 2:
            raise ValidationError("At least 2 distinct columns are required for correlation.")
        if len(col_names) > max_cols:
            raise ValidationError(
                f"Correlation matrix cannot exceed {max_cols} columns per request.",
                details={"code": "TOO_MANY_CORRELATION_COLUMNS"},
            )
        target_descs = [by_name[name] for name in col_names]
        for d in target_descs:
            if not d.is_numeric:
                raise ValidationError(
                    f"Correlation requires numeric columns; '{d.name}' has type "
                    f"'{d.inferred_type}'.",
                    details={"code": "INVALID_NUMERIC_COLUMN", "column": d.name},
                )
            if d.is_identifier_like:
                raise ValidationError(
                    f"Identifier-like column '{d.name}' is excluded from numeric correlation.",
                    details={"code": "IDENTIFIER_COLUMN_EXCLUDED", "column": d.name},
                )
    else:
        target_descs = [d for d in descriptors if d.is_numeric and not d.is_identifier_like][
            :max_cols
        ]
        col_names = [d.name for d in target_descs]

    if len(target_descs) < 2:
        warnings.append(
            "Fewer than 2 eligible non-identifier numeric columns available for correlation."
        )
        return {
            "columns": col_names,
            "method": request.method,
            "min_sample_size": request.min_sample_size,
            "filter_rules_applied": rule_count,
            "constant_columns": [],
            "pearson_matrix": {},
            "spearman_matrix": {},
            "pairs": [],
            "warnings": warnings,
            "disclaimer": (
                "Statistical correlation measures linear or monotonic association only and does "
                "not imply causation."
            ),
        }

    # Pre-check per-column variance so constant columns are identified upfront
    std_exprs = [f"STDDEV_SAMP({d.numeric_expr()})" for d in target_descs]
    std_row = execute_duckdb_fetchall(
        conn,
        f"SELECT {', '.join(std_exprs)} FROM read_parquet(?) WHERE {where_sql}",  # noqa: S608
        [pq_arg, *filter_params],
        timeout_seconds=timeout,
    )[0]
    constant_cols: list[str] = []
    for idx, d in enumerate(target_descs):
        sd = to_json_scalar(std_row[idx])
        if sd is None or float(sd) == 0.0:
            constant_cols.append(d.name)

    if constant_cols:
        warnings.append(
            f"Constant or zero-variance numeric column(s) cannot yield finite correlation: "
            f"{', '.join(constant_cols)}."
        )

    pearson_matrix: dict[str, dict[str, float | None]] = {
        a: {a: None if a in constant_cols else 1.0} for a in col_names
    }
    spearman_matrix: dict[str, dict[str, float | None]] = {
        a: {a: None if a in constant_cols else 1.0} for a in col_names
    }
    pairs: list[dict[str, Any]] = []

    const_set = set(constant_cols)
    for i in range(len(target_descs)):
        for j in range(i + 1, len(target_descs)):
            da = target_descs[i]
            db_col = target_descs[j]
            ea = da.numeric_expr()
            eb = db_col.numeric_expr()

            pair_warnings: list[str] = []
            # Pairwise valid sample count + optional Pearson
            pair_row = execute_duckdb_fetchall(
                conn,
                f"SELECT COUNT(*), CORR(a, b) FROM ("  # noqa: S608
                f"SELECT {ea} AS a, {eb} AS b FROM read_parquet(?) "
                f"WHERE {where_sql}) sub WHERE a IS NOT NULL AND b IS NOT NULL",
                [pq_arg, *filter_params],
                timeout_seconds=timeout,
            )[0]
            sample_n = int(pair_row[0] or 0)
            pear_val = (
                to_json_scalar(pair_row[1]) if request.method in ("pearson", "both") else None
            )
            spear_val: float | None = None

            if da.name in const_set or db_col.name in const_set:
                pair_warnings.append("CONSTANT_COLUMN")
                pear_val = None
            elif sample_n < request.min_sample_size:
                pair_warnings.append(
                    f"INSUFFICIENT_SAMPLE_SIZE ({sample_n} < {request.min_sample_size})"
                )
                pear_val = None
            else:
                if pear_val is not None:
                    pear_val = round(float(pear_val), 6)
                if request.method in ("spearman", "both"):
                    sp_row = execute_duckdb_fetchall(
                        conn,
                        f"WITH clean AS ("  # noqa: S608
                        f"  SELECT {ea} AS a, {eb} AS b FROM read_parquet(?) "
                        f"  WHERE {where_sql} AND ({ea}) IS NOT NULL AND ({eb}) IS NOT NULL"
                        f"), numbered AS ("
                        f"  SELECT a, b, ROW_NUMBER() OVER (ORDER BY a ASC) AS ra_rn, "
                        f"  ROW_NUMBER() OVER (ORDER BY b ASC) AS rb_rn FROM clean"
                        f"), tied AS ("
                        f"  SELECT AVG(ra_rn) OVER (PARTITION BY a) AS ra, "
                        f"  AVG(rb_rn) OVER (PARTITION BY b) AS rb FROM numbered"
                        f") SELECT CORR(ra, rb) FROM tied",
                        [pq_arg, *filter_params],
                        timeout_seconds=timeout,
                    )
                    raw_sp = to_json_scalar(sp_row[0][0]) if sp_row else None
                    spear_val = round(float(raw_sp), 6) if raw_sp is not None else None

            if request.method in ("pearson", "both"):
                pearson_matrix[da.name][db_col.name] = pear_val
                pearson_matrix[db_col.name][da.name] = pear_val
            if request.method in ("spearman", "both"):
                spearman_matrix[da.name][db_col.name] = spear_val
                spearman_matrix[db_col.name][da.name] = spear_val

            rep_r = pear_val if pear_val is not None else spear_val
            pairs.append(
                {
                    "column_a": da.name,
                    "column_b": db_col.name,
                    "sample_count": sample_n,
                    "pearson_r": pear_val if request.method in ("pearson", "both") else None,
                    "spearman_rho": spear_val if request.method in ("spearman", "both") else None,
                    "strength": _strength_label(rep_r),
                    "warnings": pair_warnings,
                }
            )

    pairs.sort(
        key=lambda item: abs(item["pearson_r"] or item["spearman_rho"] or 0.0),
        reverse=True,
    )

    return {
        "columns": col_names,
        "method": request.method,
        "min_sample_size": request.min_sample_size,
        "filter_rules_applied": rule_count,
        "constant_columns": constant_cols,
        "pearson_matrix": pearson_matrix if request.method in ("pearson", "both") else {},
        "spearman_matrix": spearman_matrix if request.method in ("spearman", "both") else {},
        "pairs": pairs,
        "warnings": warnings,
        "disclaimer": (
            "Statistical correlation measures linear or monotonic association only and does not "
            "imply causation."
        ),
    }
