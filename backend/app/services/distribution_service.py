"""Deterministic numeric histogram and categorical distribution analysis."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import duckdb

from app.core.config import Settings
from app.schemas.analytics import CategoricalAnalysisRequest, DistributionAnalysisRequest
from app.services.aggregation_service import run_categorical_analysis
from app.services.analytics_source import ColumnDescriptor
from app.services.filter_service import compile_filter_group
from app.utils.duckdb_helpers import (
    execute_duckdb_fetchall,
    to_json_scalar,
    validate_columns_exist,
)


def run_distribution_analysis(
    conn: duckdb.DuckDBPyConnection,
    parquet_path: Path,
    descriptors: list[ColumnDescriptor],
    by_name: dict[str, ColumnDescriptor],
    request: DistributionAnalysisRequest,
    settings: Settings,
) -> dict[str, Any]:
    """Analyze deterministic equal-width histograms (numeric) or category frequencies."""
    pq_arg = str(parquet_path)
    timeout = settings.ANALYTICS_QUERY_TIMEOUT_SECONDS
    validate_columns_exist([request.column], by_name.keys())
    desc = by_name[request.column]

    if not desc.is_numeric or desc.is_identifier_like:
        cat_req = CategoricalAnalysisRequest(
            cleaning_run_id=request.cleaning_run_id,
            analysis_name=request.analysis_name,
            save_result=request.save_result,
            columns=[desc.name],
            top_n=min(request.top_n, settings.ANALYTICS_MAX_TOP_N_CATEGORIES),
            filters=request.filters,
        )
        cat_res = run_categorical_analysis(
            conn, parquet_path, descriptors, by_name, cat_req, settings
        )
        col_data = cat_res["columns"][0]
        warnings = list(cat_res["warnings"]) + list(col_data.get("warnings", []))
        if desc.is_identifier_like and desc.is_numeric:
            warnings.append(
                f"Identifier column '{desc.name}' analyzed as discrete categorical frequencies "
                "instead of continuous histogram bins."
            )
        return {
            "column_name": desc.name,
            "inferred_type": desc.inferred_type,
            "distribution_kind": "categorical",
            "matched_rows": cat_res["matched_rows"],
            "filter_rules_applied": cat_res["filter_rules_applied"],
            "categorical": col_data,
            "numeric": None,
            "warnings": warnings,
        }

    # Numeric histogram path
    bins = min(request.bins, settings.ANALYTICS_MAX_HISTOGRAM_BINS)
    where_sql, filter_params, rule_count = compile_filter_group(request.filters, by_name, settings)
    num = desc.numeric_expr()
    warnings: list[str] = []

    stat_row = execute_duckdb_fetchall(
        conn,
        f"SELECT COUNT(*), COUNT({num}), "  # noqa: S608
        f"MIN({num}), MAX({num}), AVG({num}), MEDIAN({num}), STDDEV_SAMP({num}), "
        f"QUANTILE_CONT({num}, 0.25), QUANTILE_CONT({num}, 0.75), "
        f"QUANTILE_CONT({num}, 0.05), QUANTILE_CONT({num}, 0.95) "
        f"FROM read_parquet(?) WHERE {where_sql}",
        [pq_arg, *filter_params],
        timeout_seconds=timeout,
    )[0]
    matched_rows = int(stat_row[0] or 0)
    valid_count = int(stat_row[1] or 0)
    min_val = to_json_scalar(stat_row[2])
    max_val = to_json_scalar(stat_row[3])
    mean_val = to_json_scalar(stat_row[4])
    median_val = to_json_scalar(stat_row[5])
    stddev_val = to_json_scalar(stat_row[6])
    q25_val = to_json_scalar(stat_row[7])
    q75_val = to_json_scalar(stat_row[8])
    p05_val = to_json_scalar(stat_row[9])
    p95_val = to_json_scalar(stat_row[10])

    outlier_count = 0
    if q25_val is not None and q75_val is not None:
        iqr_val = float(q75_val) - float(q25_val)
        if iqr_val > 0 and valid_count >= 4:
            out_row = execute_duckdb_fetchall(
                conn,
                f"SELECT COALESCE(SUM(CASE WHEN {num} IS NOT NULL AND ({num} < ? OR {num} > ?) "  # noqa: S608
                f"THEN 1 ELSE 0 END), 0) FROM read_parquet(?) WHERE {where_sql}",
                [
                    float(q25_val) - 1.5 * iqr_val,
                    float(q75_val) + 1.5 * iqr_val,
                    pq_arg,
                    *filter_params,
                ],
                timeout_seconds=timeout,
            )[0]
            outlier_count = int(out_row[0] or 0)

    histogram_bins: list[dict[str, Any]] = []
    if valid_count == 0 or min_val is None or max_val is None:
        warnings.append("Zero finite numeric values matched for histogram construction.")
    elif float(min_val) == float(max_val):
        warnings.append("Column has constant value; returned a single degenerate bin.")
        histogram_bins.append(
            {
                "bin_index": 0,
                "lower_bound": float(min_val),
                "upper_bound": float(max_val),
                "inclusive_upper": True,
                "count": valid_count,
                "relative_frequency": 1.0,
            }
        )
    else:
        lo = float(min_val)
        hi = float(max_val)
        width = (hi - lo) / bins
        bin_rows = execute_duckdb_fetchall(
            conn,
            f"SELECT LEAST(? - 1, GREATEST(0, CAST(FLOOR(({num} - ?) / ?) AS INTEGER))) AS b_idx, "  # noqa: S608
            f"COUNT(*) AS cnt "
            f"FROM read_parquet(?) WHERE {where_sql} AND ({num}) IS NOT NULL "
            f"GROUP BY b_idx ORDER BY b_idx ASC",
            [bins, lo, width, pq_arg, *filter_params],
            timeout_seconds=timeout,
        )
        counts_by_idx = {int(r[0]): int(r[1]) for r in bin_rows}
        for idx in range(bins):
            b_lo = lo + idx * width
            b_hi = hi if idx == bins - 1 else lo + (idx + 1) * width
            cnt = counts_by_idx.get(idx, 0)
            histogram_bins.append(
                {
                    "bin_index": idx,
                    "lower_bound": round(b_lo, 6),
                    "upper_bound": round(b_hi, 6),
                    "inclusive_upper": idx == bins - 1,
                    "count": cnt,
                    "relative_frequency": round(cnt / valid_count, 6),
                }
            )

    return {
        "column_name": desc.name,
        "inferred_type": desc.inferred_type,
        "distribution_kind": "numeric",
        "matched_rows": matched_rows,
        "filter_rules_applied": rule_count,
        "categorical": None,
        "numeric": {
            "valid_count": valid_count,
            "min": min_val,
            "max": max_val,
            "mean": mean_val,
            "median": median_val,
            "stddev": stddev_val,
            "quantiles": {
                "p05": p05_val,
                "q25": q25_val,
                "median": median_val,
                "q75": q75_val,
                "p95": p95_val,
            },
            "outlier_count": outlier_count,
            "bins_requested": bins,
            "bins": histogram_bins,
        },
        "warnings": warnings,
    }
