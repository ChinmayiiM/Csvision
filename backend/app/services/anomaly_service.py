"""Deterministic IQR and Z-score anomaly detection engine over DuckDB."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import duckdb

from app.core.config import Settings
from app.core.exceptions import ValidationError
from app.schemas.analytics import OutlierAnalysisRequest
from app.services.analytics_source import ColumnDescriptor
from app.services.filter_service import compile_filter_group
from app.utils.duckdb_helpers import (
    execute_duckdb_fetchall,
    quote_ident,
    to_json_scalar,
    validate_columns_exist,
)

_ANOMALY_DISCLAIMER = (
    "Statistical outliers reflect mathematical deviation from typical values in this sample "
    "and do not automatically indicate data errors or fraud."
)


def run_outlier_analysis(
    conn: duckdb.DuckDBPyConnection,
    parquet_path: Path,
    descriptors: list[ColumnDescriptor],
    by_name: dict[str, ColumnDescriptor],
    request: OutlierAnalysisRequest,
    settings: Settings,
) -> dict[str, Any]:
    """Evaluate IQR and/or Z-score anomalies across non-identifier numeric columns."""
    pq_arg = str(parquet_path)
    timeout = settings.ANALYTICS_QUERY_TIMEOUT_SECONDS
    max_examples = settings.ANALYTICS_MAX_ANOMALY_EXAMPLES
    where_sql, filter_params, rule_count = compile_filter_group(request.filters, by_name, settings)
    warnings: list[str] = []

    if request.columns is not None:
        validate_columns_exist(request.columns, by_name.keys())
        target_descs = [by_name[name] for name in dict.fromkeys(request.columns)]
        for d in target_descs:
            if not d.is_numeric:
                raise ValidationError(
                    f"Outlier detection requires numeric columns; '{d.name}' is "
                    f"'{d.inferred_type}'.",
                    details={"code": "INVALID_NUMERIC_COLUMN", "column": d.name},
                )
            if d.is_identifier_like:
                raise ValidationError(
                    f"Identifier-like column '{d.name}' is excluded from outlier detection.",
                    details={"code": "IDENTIFIER_COLUMN_EXCLUDED", "column": d.name},
                )
    else:
        target_descs = [d for d in descriptors if d.is_numeric and not d.is_identifier_like]

    match_row = execute_duckdb_fetchall(
        conn,
        f"SELECT COUNT(*) FROM read_parquet(?) WHERE {where_sql}",  # noqa: S608
        [pq_arg, *filter_params],
        timeout_seconds=timeout,
    )
    matched_rows = int(match_row[0][0]) if match_row else 0

    if not target_descs:
        warnings.append(
            "No eligible non-identifier numeric columns available for outlier analysis."
        )
        return {
            "method": request.method,
            "parameters": {
                "iqr_multiplier": request.iqr_multiplier,
                "zscore_threshold": request.zscore_threshold,
                "min_observations": request.min_observations,
            },
            "matched_rows": matched_rows,
            "filter_rules_applied": rule_count,
            "columns": [],
            "warnings": warnings,
            "note": _ANOMALY_DISCLAIMER,
        }

    columns_out: list[dict[str, Any]] = []
    for d in target_descs:
        q = quote_ident(d.name)
        num = d.numeric_expr()
        nf_expr = (
            f"COALESCE(SUM(CASE WHEN {q} IS NOT NULL AND NOT isfinite(CAST({q} AS DOUBLE)) "
            f"THEN 1 ELSE 0 END), 0)"
            if d.is_numeric_storage
            else "0"
        )
        stat_row = execute_duckdb_fetchall(
            conn,
            f"SELECT COUNT({num}), {nf_expr}, "  # noqa: S608
            f"AVG({num}), STDDEV_SAMP({num}), "
            f"QUANTILE_CONT({num}, 0.25), QUANTILE_CONT({num}, 0.75) "
            f"FROM read_parquet(?) WHERE {where_sql}",
            [pq_arg, *filter_params],
            timeout_seconds=timeout,
        )[0]
        valid_count = int(stat_row[0] or 0)
        non_finite_count = int(stat_row[1] or 0)
        mean_val = to_json_scalar(stat_row[2])
        stddev_val = to_json_scalar(stat_row[3])
        q25_val = to_json_scalar(stat_row[4])
        q75_val = to_json_scalar(stat_row[5])

        col_warnings: list[str] = []
        iqr_val: float | None = None
        lower_fence: float | None = None
        upper_fence: float | None = None
        iqr_low = 0
        iqr_high = 0
        z_count = 0
        examples: list[dict[str, Any]] = []

        if valid_count < request.min_observations:
            col_warnings.append(
                f"Insufficient finite observations ({valid_count} < {request.min_observations}); "
                "outlier evaluation skipped."
            )
            columns_out.append(
                {
                    "column_name": d.name,
                    "valid_count": valid_count,
                    "non_finite_count": non_finite_count,
                    "anomaly_count": 0,
                    "anomaly_percentage": 0.0,
                    "iqr_summary": None,
                    "zscore_summary": None,
                    "examples": [],
                    "warnings": col_warnings,
                }
            )
            continue

        assert q25_val is not None and q75_val is not None
        iqr_val = float(q75_val) - float(q25_val)
        use_iqr = request.method in ("iqr", "both")
        use_z = request.method in ("zscore", "both")

        predicates_for_examples: list[str] = []

        iqr_summary: dict[str, Any] | None = None
        if use_iqr:
            if iqr_val <= 0.0:
                col_warnings.append("Zero IQR spread; IQR outlier detection yields 0 anomalies.")
                iqr_summary = {
                    "q25": q25_val,
                    "q75": q75_val,
                    "iqr": 0.0,
                    "lower_fence": q25_val,
                    "upper_fence": q75_val,
                    "low_outliers": 0,
                    "high_outliers": 0,
                    "total_outliers": 0,
                }
            else:
                lower_fence = float(q25_val) - request.iqr_multiplier * iqr_val
                upper_fence = float(q75_val) + request.iqr_multiplier * iqr_val
                iqr_row = execute_duckdb_fetchall(
                    conn,
                    f"SELECT "  # noqa: S608
                    f"COALESCE(SUM(CASE WHEN ({num}) < ? THEN 1 ELSE 0 END), 0), "
                    f"COALESCE(SUM(CASE WHEN ({num}) > ? THEN 1 ELSE 0 END), 0) "
                    f"FROM read_parquet(?) WHERE {where_sql} AND ({num}) IS NOT NULL",
                    [lower_fence, upper_fence, pq_arg, *filter_params],
                    timeout_seconds=timeout,
                )[0]
                iqr_low = int(iqr_row[0] or 0)
                iqr_high = int(iqr_row[1] or 0)
                iqr_summary = {
                    "q25": q25_val,
                    "q75": q75_val,
                    "iqr": round(iqr_val, 6),
                    "lower_fence": round(lower_fence, 6),
                    "upper_fence": round(upper_fence, 6),
                    "low_outliers": iqr_low,
                    "high_outliers": iqr_high,
                    "total_outliers": iqr_low + iqr_high,
                }
                predicates_for_examples.append(
                    f"(({num}) < {lower_fence!r} OR ({num}) > {upper_fence!r})"
                )

        zscore_summary: dict[str, Any] | None = None
        if use_z:
            if stddev_val is None or float(stddev_val) <= 0.0 or mean_val is None:
                col_warnings.append(
                    "Zero standard deviation (constant column); Z-score anomaly detection skipped."
                )
                zscore_summary = {
                    "mean": mean_val,
                    "stddev": 0.0 if stddev_val == 0 else stddev_val,
                    "threshold": request.zscore_threshold,
                    "total_outliers": 0,
                }
            else:
                z_lo = float(mean_val) - request.zscore_threshold * float(stddev_val)
                z_hi = float(mean_val) + request.zscore_threshold * float(stddev_val)
                z_row = execute_duckdb_fetchall(
                    conn,
                    f"SELECT COALESCE(SUM(CASE WHEN ({num}) < ? OR ({num}) > ? "  # noqa: S608
                    f"THEN 1 ELSE 0 END), 0) "
                    f"FROM read_parquet(?) WHERE {where_sql} AND ({num}) IS NOT NULL",
                    [z_lo, z_hi, pq_arg, *filter_params],
                    timeout_seconds=timeout,
                )[0]
                z_count = int(z_row[0] or 0)
                zscore_summary = {
                    "mean": mean_val,
                    "stddev": stddev_val,
                    "threshold": request.zscore_threshold,
                    "lower_bound": round(z_lo, 6),
                    "upper_bound": round(z_hi, 6),
                    "total_outliers": z_count,
                }
                if not predicates_for_examples:
                    predicates_for_examples.append(f"(({num}) < {z_lo!r} OR ({num}) > {z_hi!r})")

        if predicates_for_examples:
            ex_pred = " OR ".join(predicates_for_examples)
            if use_iqr and lower_fence is not None and upper_fence is not None:
                total_anom = iqr_low + iqr_high
            else:
                total_anom = z_count

            if total_anom > 0:
                ref_mid = (
                    float(q25_val + q75_val) / 2.0
                    if use_iqr and q25_val is not None and q75_val is not None
                    else float(mean_val or 0.0)
                )
                ex_rows = execute_duckdb_fetchall(
                    conn,
                    f"WITH indexed AS ("  # noqa: S608
                    f"  SELECT {num} AS val, ROW_NUMBER() OVER () AS row_position "
                    f"  FROM read_parquet(?) WHERE {where_sql}"
                    f") SELECT val, row_position FROM indexed "
                    f"WHERE val IS NOT NULL AND ({ex_pred.replace(num, 'val')}) "
                    f"ORDER BY ABS(val - ?) DESC LIMIT ?",
                    [pq_arg, *filter_params, ref_mid, max_examples],
                    timeout_seconds=timeout,
                )
                for val_raw, pos_raw in ex_rows:
                    v_num = to_json_scalar(val_raw)
                    direction = (
                        "high"
                        if (isinstance(v_num, int | float) and float(v_num) >= ref_mid)
                        else "low"
                    )
                    examples.append(
                        {
                            "row_position": int(pos_raw),
                            "value": v_num,
                            "direction": direction,
                        }
                    )
        else:
            total_anom = 0

        anom_pct = round((total_anom / valid_count) * 100.0, 2) if valid_count > 0 else 0.0
        columns_out.append(
            {
                "column_name": d.name,
                "valid_count": valid_count,
                "non_finite_count": non_finite_count,
                "anomaly_count": total_anom,
                "anomaly_percentage": anom_pct,
                "iqr_summary": iqr_summary,
                "zscore_summary": zscore_summary,
                "examples": examples,
                "warnings": col_warnings,
            }
        )

    return {
        "method": request.method,
        "parameters": {
            "iqr_multiplier": request.iqr_multiplier,
            "zscore_threshold": request.zscore_threshold,
            "min_observations": request.min_observations,
        },
        "matched_rows": matched_rows,
        "filter_rules_applied": rule_count,
        "columns": columns_out,
        "warnings": warnings,
        "note": _ANOMALY_DISCLAIMER,
    }
