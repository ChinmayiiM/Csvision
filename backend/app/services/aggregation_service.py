"""Deterministic numeric, categorical, and grouped aggregation services in DuckDB."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import duckdb

from app.core.config import Settings
from app.core.exceptions import ValidationError
from app.schemas.analytics import (
    AggregationFunction,
    CategoricalAnalysisRequest,
    GroupedAggregationRequest,
    NumericAnalysisRequest,
)
from app.services.analytics_source import ColumnDescriptor
from app.services.filter_service import compile_filter_group
from app.utils.duckdb_helpers import (
    execute_duckdb_fetchall,
    quote_ident,
    to_json_scalar,
    truncate_example,
    validate_columns_exist,
)

_SAFE_ALIAS_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,79}$")


def _safe_pct(part: int | float | None, total: int | float | None) -> float:
    if part is None or not total or total <= 0:
        return 0.0
    return round((float(part) / float(total)) * 100.0, 2)


def run_numeric_analysis(
    conn: duckdb.DuckDBPyConnection,
    parquet_path: Path,
    descriptors: list[ColumnDescriptor],
    by_name: dict[str, ColumnDescriptor],
    request: NumericAnalysisRequest,
    settings: Settings,
) -> dict[str, Any]:
    """Compute bounded numeric statistics across eligible numeric columns."""
    pq_arg = str(parquet_path)
    where_sql, filter_params, rule_count = compile_filter_group(request.filters, by_name, settings)
    timeout = settings.ANALYTICS_QUERY_TIMEOUT_SECONDS
    warnings: list[str] = []

    if request.columns is not None:
        validate_columns_exist(request.columns, by_name.keys())
        target_descs = [by_name[name] for name in dict.fromkeys(request.columns)]
        for desc in target_descs:
            if not desc.is_numeric:
                raise ValidationError(
                    f"Column '{desc.name}' has type '{desc.inferred_type}' and is not numeric.",
                    details={"code": "INVALID_NUMERIC_COLUMN", "column": desc.name},
                )
            if desc.is_identifier_like and not request.allow_identifier_metrics:
                raise ValidationError(
                    f"Column '{desc.name}' is marked as an identifier and excluded from "
                    "arithmetic metrics by default.",
                    details={"code": "IDENTIFIER_COLUMN_EXCLUDED", "column": desc.name},
                )
            if desc.is_identifier_like and request.allow_identifier_metrics:
                warnings.append(
                    f"Identifier column '{desc.name}' included via explicit override; "
                    "sums and averages may not reflect quantitative measurements."
                )
    else:
        target_descs = [d for d in descriptors if d.is_numeric and not d.is_identifier_like]
        skipped_ids = [d.name for d in descriptors if d.is_numeric and d.is_identifier_like]
        if skipped_ids:
            warnings.append(
                f"Excluded numeric identifier-like column(s) by default: {', '.join(skipped_ids)}."
            )

    match_row = execute_duckdb_fetchall(
        conn,
        f"SELECT COUNT(*) FROM read_parquet(?) WHERE {where_sql}",  # noqa: S608
        [pq_arg, *filter_params],
        timeout_seconds=timeout,
    )
    matched_rows = int(match_row[0][0]) if match_row else 0

    if not target_descs:
        warnings.append("No eligible non-identifier numeric columns found in this dataset source.")
        return {
            "matched_rows": matched_rows,
            "filter_rules_applied": rule_count,
            "columns": [],
            "warnings": warnings,
        }

    if matched_rows == 0:
        warnings.append("Zero rows matched the active filter/source selection.")
        return {
            "matched_rows": 0,
            "filter_rules_applied": rule_count,
            "columns": [
                {
                    "column_name": d.name,
                    "inferred_type": d.inferred_type,
                    "is_identifier_like": d.is_identifier_like,
                    "total_count": 0,
                    "valid_count": 0,
                    "missing_count": 0,
                    "non_finite_count": 0,
                    "distinct_count": 0,
                    "sum": None,
                    "min": None,
                    "max": None,
                    "mean": None,
                    "median": None,
                    "stddev": None,
                    "variance": None,
                    "q25": None,
                    "q75": None,
                    "p05": None,
                    "p10": None,
                    "p90": None,
                    "p95": None,
                    "iqr": None,
                    "zero_count": 0,
                    "negative_count": 0,
                    "outlier_count": 0,
                }
                for d in target_descs
            ],
            "warnings": warnings,
        }

    select_parts: list[str] = []
    for idx, desc in enumerate(target_descs):
        q = quote_ident(desc.name)
        num = desc.numeric_expr()
        if desc.is_numeric_storage:
            nf_expr = (
                f"COALESCE(SUM(CASE WHEN {q} IS NOT NULL "
                f"AND NOT isfinite(CAST({q} AS DOUBLE)) THEN 1 ELSE 0 END), 0)"
            )
        else:
            nf_expr = (
                f"COALESCE(SUM(CASE WHEN {q} IS NOT NULL AND TRIM(CAST({q} AS VARCHAR)) != '' "
                f"AND ({num}) IS NULL THEN 1 ELSE 0 END), 0)"
            )
        p = f"c{idx}"
        select_parts.extend(
            [
                f"COUNT({num}) AS {p}_valid",
                f"COALESCE(SUM(CASE WHEN {q} IS NULL THEN 1 ELSE 0 END), 0) AS {p}_nulls",
                f"{nf_expr} AS {p}_nf",
                f"COUNT(DISTINCT {num}) AS {p}_distinct",
                f"SUM({num}) AS {p}_sum",
                f"MIN({num}) AS {p}_min",
                f"MAX({num}) AS {p}_max",
                f"AVG({num}) AS {p}_mean",
                f"MEDIAN({num}) AS {p}_median",
                f"STDDEV_SAMP({num}) AS {p}_stddev",
                f"VAR_SAMP({num}) AS {p}_var",
                f"QUANTILE_CONT({num}, 0.25) AS {p}_q25",
                f"QUANTILE_CONT({num}, 0.75) AS {p}_q75",
                f"QUANTILE_CONT({num}, 0.05) AS {p}_p05",
                f"QUANTILE_CONT({num}, 0.10) AS {p}_p10",
                f"QUANTILE_CONT({num}, 0.90) AS {p}_p90",
                f"QUANTILE_CONT({num}, 0.95) AS {p}_p95",
                f"COALESCE(SUM(CASE WHEN {num} = 0 THEN 1 ELSE 0 END), 0) AS {p}_zeros",
                f"COALESCE(SUM(CASE WHEN {num} < 0 THEN 1 ELSE 0 END), 0) AS {p}_neg",
            ]
        )

    agg_sql = f"SELECT {', '.join(select_parts)} FROM read_parquet(?) WHERE {where_sql}"  # noqa: S608
    agg_row = execute_duckdb_fetchall(
        conn, agg_sql, [pq_arg, *filter_params], timeout_seconds=timeout
    )[0]

    column_results: list[dict[str, Any]] = []
    stride = 19
    for idx, desc in enumerate(target_descs):
        chunk = agg_row[idx * stride : (idx + 1) * stride]
        valid_count = int(chunk[0] or 0)
        null_count = int(chunk[1] or 0)
        non_finite_count = int(chunk[2] or 0)
        distinct_count = int(chunk[3] or 0)
        sum_val = to_json_scalar(chunk[4])
        min_val = to_json_scalar(chunk[5])
        max_val = to_json_scalar(chunk[6])
        mean_val = to_json_scalar(chunk[7])
        median_val = to_json_scalar(chunk[8])
        stddev_val = to_json_scalar(chunk[9])
        var_val = to_json_scalar(chunk[10])
        q25_val = to_json_scalar(chunk[11])
        q75_val = to_json_scalar(chunk[12])
        p05_val = to_json_scalar(chunk[13])
        p10_val = to_json_scalar(chunk[14])
        p90_val = to_json_scalar(chunk[15])
        p95_val = to_json_scalar(chunk[16])
        zeros = int(chunk[17] or 0)
        negs = int(chunk[18] or 0)

        iqr_val: float | None = None
        outlier_count = 0
        if q25_val is not None and q75_val is not None:
            iqr_val = round(float(q75_val) - float(q25_val), 6)
            if iqr_val > 0 and valid_count >= 4:
                low_f = float(q25_val) - 1.5 * iqr_val
                high_f = float(q75_val) + 1.5 * iqr_val
                num = desc.numeric_expr()
                out_res = execute_duckdb_fetchall(
                    conn,
                    f"SELECT COALESCE(SUM(CASE WHEN {num} IS NOT NULL "  # noqa: S608
                    f"AND ({num} < ? OR {num} > ?) THEN 1 ELSE 0 END), 0) "
                    f"FROM read_parquet(?) WHERE {where_sql}",
                    [low_f, high_f, pq_arg, *filter_params],
                    timeout_seconds=timeout,
                )
                outlier_count = int(out_res[0][0]) if out_res else 0

        if valid_count == 0:
            warnings.append(f"Column '{desc.name}' has zero finite non-null numeric observations.")

        column_results.append(
            {
                "column_name": desc.name,
                "inferred_type": desc.inferred_type,
                "is_identifier_like": desc.is_identifier_like,
                "total_count": matched_rows,
                "valid_count": valid_count,
                "missing_count": null_count,
                "non_finite_count": non_finite_count,
                "distinct_count": distinct_count,
                "sum": sum_val,
                "min": min_val,
                "max": max_val,
                "mean": mean_val,
                "median": median_val,
                "stddev": stddev_val,
                "variance": var_val,
                "q25": q25_val,
                "q75": q75_val,
                "p05": p05_val,
                "p10": p10_val,
                "p90": p90_val,
                "p95": p95_val,
                "iqr": iqr_val,
                "zero_count": zeros,
                "negative_count": negs,
                "outlier_count": outlier_count,
            }
        )

    return {
        "matched_rows": matched_rows,
        "filter_rules_applied": rule_count,
        "columns": column_results,
        "warnings": warnings,
    }


def run_categorical_analysis(
    conn: duckdb.DuckDBPyConnection,
    parquet_path: Path,
    descriptors: list[ColumnDescriptor],
    by_name: dict[str, ColumnDescriptor],
    request: CategoricalAnalysisRequest,
    settings: Settings,
) -> dict[str, Any]:
    """Compute bounded top-N frequencies, percentages, and rare-category counts."""
    pq_arg = str(parquet_path)
    where_sql, filter_params, rule_count = compile_filter_group(request.filters, by_name, settings)
    timeout = settings.ANALYTICS_QUERY_TIMEOUT_SECONDS
    top_n = min(request.top_n, settings.ANALYTICS_MAX_TOP_N_CATEGORIES)
    warnings: list[str] = []

    if request.columns is not None:
        validate_columns_exist(request.columns, by_name.keys())
        target_descs = [by_name[name] for name in dict.fromkeys(request.columns)]
    else:
        target_descs = [
            d for d in descriptors if (d.is_text or d.is_boolean) and not d.is_identifier_like
        ][:10]
        if not target_descs:
            target_descs = [d for d in descriptors if d.is_text or d.is_boolean][:5]

    match_row = execute_duckdb_fetchall(
        conn,
        f"SELECT COUNT(*) FROM read_parquet(?) WHERE {where_sql}",  # noqa: S608
        [pq_arg, *filter_params],
        timeout_seconds=timeout,
    )
    matched_rows = int(match_row[0][0]) if match_row else 0

    if not target_descs:
        warnings.append("No categorical or boolean columns available in this dataset source.")
        return {
            "matched_rows": matched_rows,
            "filter_rules_applied": rule_count,
            "top_n": top_n,
            "columns": [],
            "warnings": warnings,
        }

    columns_out: list[dict[str, Any]] = []
    for desc in target_descs:
        q = quote_ident(desc.name)
        empty_expr = (
            f"COALESCE(SUM(CASE WHEN CAST({q} AS VARCHAR) = '' THEN 1 ELSE 0 END), 0)"
            if desc.is_text
            else "0"
        )
        stat_row = execute_duckdb_fetchall(
            conn,
            f"SELECT COUNT({q}), "  # noqa: S608
            f"COALESCE(SUM(CASE WHEN {q} IS NULL THEN 1 ELSE 0 END), 0), "
            f"{empty_expr}, "
            f"COUNT(DISTINCT {q}) "
            f"FROM read_parquet(?) WHERE {where_sql}",
            [pq_arg, *filter_params],
            timeout_seconds=timeout,
        )[0]
        non_null_count = int(stat_row[0] or 0)
        missing_count = int(stat_row[1] or 0)
        empty_string_count = int(stat_row[2] or 0)
        distinct_count = int(stat_row[3] or 0)

        top_rows = execute_duckdb_fetchall(
            conn,
            f"SELECT CAST({q} AS VARCHAR) AS val, COUNT(*) AS cnt "  # noqa: S608
            f"FROM read_parquet(?) WHERE {where_sql} AND {q} IS NOT NULL "
            f"GROUP BY {q} ORDER BY cnt DESC, val ASC LIMIT ?",
            [pq_arg, *filter_params, top_n],
            timeout_seconds=timeout,
        )

        top_values: list[dict[str, Any]] = []
        top_sum = 0
        for val_raw, cnt_raw in top_rows:
            cnt = int(cnt_raw)
            top_sum += cnt
            top_values.append(
                {
                    "value": "" if val_raw is None else str(val_raw),
                    "count": cnt,
                    "percentage_of_non_null": _safe_pct(cnt, non_null_count),
                    "percentage_of_total": _safe_pct(cnt, matched_rows),
                }
            )

        remaining_distinct = max(0, distinct_count - len(top_values))
        remaining_rows = max(0, non_null_count - top_sum)

        rare_count = 0
        rare_examples: list[str] = []
        if non_null_count > 0 and distinct_count > 1:
            rare_threshold = max(1, int(non_null_count * 0.01))
            rare_stat = execute_duckdb_fetchall(
                conn,
                f"SELECT COUNT(*) FROM ("  # noqa: S608
                f"SELECT {q}, COUNT(*) AS c FROM read_parquet(?) "
                f"WHERE {where_sql} AND {q} IS NOT NULL GROUP BY {q} "
                f"HAVING c <= ?) sub",
                [pq_arg, *filter_params, rare_threshold],
                timeout_seconds=timeout,
            )
            rare_count = int(rare_stat[0][0]) if rare_stat else 0
            if rare_count > 0:
                ex_rows = execute_duckdb_fetchall(
                    conn,
                    f"SELECT CAST({q} AS VARCHAR) AS val, COUNT(*) AS c FROM read_parquet(?) "  # noqa: S608
                    f"WHERE {where_sql} AND {q} IS NOT NULL GROUP BY {q} "
                    f"HAVING c <= ? ORDER BY c ASC, val ASC LIMIT 5",
                    [pq_arg, *filter_params, rare_threshold],
                    timeout_seconds=timeout,
                )
                rare_examples = [truncate_example(r[0]) for r in ex_rows]

        is_high_cardinality = distinct_count > top_n or distinct_count > 100
        col_warnings: list[str] = []
        if is_high_cardinality:
            col_warnings.append(
                f"Column '{desc.name}' has {distinct_count} distinct values; "
                f"frequency output bounded to top {top_n}."
            )
        if empty_string_count > 0:
            col_warnings.append(
                f"Column '{desc.name}' has {empty_string_count} empty-string ('') values distinct "
                "from SQL NULL."
            )

        columns_out.append(
            {
                "column_name": desc.name,
                "inferred_type": desc.inferred_type,
                "total_count": matched_rows,
                "non_null_count": non_null_count,
                "missing_count": missing_count,
                "empty_string_count": empty_string_count,
                "distinct_count": distinct_count,
                "is_high_cardinality": is_high_cardinality,
                "top_values": top_values,
                "remaining_distinct_count": remaining_distinct,
                "remaining_row_count": remaining_rows,
                "rare_category_count": rare_count,
                "rare_examples": rare_examples,
                "warnings": col_warnings,
            }
        )

    return {
        "matched_rows": matched_rows,
        "filter_rules_applied": rule_count,
        "top_n": top_n,
        "columns": columns_out,
        "warnings": warnings,
    }


def _build_metric_sql(
    fn: AggregationFunction,
    column: str | None,
    by_name: dict[str, ColumnDescriptor],
) -> tuple[str, ColumnDescriptor | None]:
    if fn == AggregationFunction.COUNT:
        if column is None:
            return "COUNT(*)", None
        validate_columns_exist([column], by_name.keys())
        desc = by_name[column]
        return f"COUNT({quote_ident(desc.name)})", desc

    assert column is not None
    validate_columns_exist([column], by_name.keys())
    desc = by_name[column]

    if fn == AggregationFunction.COUNT_DISTINCT:
        return f"COUNT(DISTINCT {quote_ident(desc.name)})", desc

    if fn in (AggregationFunction.MIN, AggregationFunction.MAX):
        if desc.is_numeric:
            return f"{fn.value}({desc.numeric_expr()})", desc
        if desc.is_temporal:
            return f"{fn.value}({desc.temporal_expr()})", desc
        return f"{fn.value}({quote_ident(desc.name)})", desc

    # Numeric-only quantitative aggregations
    if not desc.is_numeric:
        raise ValidationError(
            f"Aggregation '{fn.value}' requires a numeric column; '{desc.name}' "
            f"has type '{desc.inferred_type}'.",
            details={
                "code": "INCOMPATIBLE_AGGREGATION_TYPE",
                "column": desc.name,
                "function": fn.value,
            },
        )
    if desc.is_identifier_like:
        raise ValidationError(
            f"Aggregation '{fn.value}' cannot be applied to identifier-like column '{desc.name}'.",
            details={
                "code": "IDENTIFIER_AGGREGATION_FORBIDDEN",
                "column": desc.name,
                "function": fn.value,
            },
        )

    num_expr = desc.numeric_expr()
    sql_fn = {
        AggregationFunction.SUM: "SUM",
        AggregationFunction.AVG: "AVG",
        AggregationFunction.MEDIAN: "MEDIAN",
        AggregationFunction.STDDEV: "STDDEV_SAMP",
        AggregationFunction.VARIANCE: "VAR_SAMP",
    }[fn]
    return f"{sql_fn}({num_expr})", desc


def run_grouped_aggregation(
    conn: duckdb.DuckDBPyConnection,
    parquet_path: Path,
    by_name: dict[str, ColumnDescriptor],
    request: GroupedAggregationRequest,
    settings: Settings,
) -> dict[str, Any]:
    """Execute a multi-column grouped aggregation query safely via parameterized DuckDB."""
    pq_arg = str(parquet_path)
    timeout = settings.ANALYTICS_QUERY_TIMEOUT_SECONDS
    if len(request.group_by) > settings.ANALYTICS_MAX_GROUP_BY_COLUMNS:
        raise ValidationError(
            f"Cannot group by more than {settings.ANALYTICS_MAX_GROUP_BY_COLUMNS} columns.",
            details={"code": "TOO_MANY_GROUP_COLUMNS"},
        )
    limit = min(request.limit, settings.ANALYTICS_MAX_GROUP_RESULT_ROWS)
    validate_columns_exist(request.group_by, by_name.keys())
    group_cols = list(dict.fromkeys(request.group_by))

    where_sql, filter_params, rule_count = compile_filter_group(request.filters, by_name, settings)

    seen_aliases: set[str] = set(group_cols) | {"_group_count", "_group_percentage"}
    metric_defs: list[tuple[str, str, AggregationFunction, str | None]] = []
    for idx, spec in enumerate(request.metrics):
        default_alias = (
            f"{spec.function.value.lower()}_{spec.column or 'rows'}"
            if idx == 0 or spec.column
            else f"{spec.function.value.lower()}_{idx}"
        )
        alias = spec.alias or default_alias
        if not _SAFE_ALIAS_PATTERN.match(alias):
            raise ValidationError(
                f"Invalid metric alias '{alias}'. Use alphanumeric characters and underscores.",
                details={"code": "INVALID_METRIC_ALIAS"},
            )
        if alias in seen_aliases:
            alias = f"{alias}_{idx}"
        seen_aliases.add(alias)
        expr, _ = _build_metric_sql(spec.function, spec.column, by_name)
        metric_defs.append((alias, expr, spec.function, spec.column))

    allowed_sort_cols = set(group_cols) | {"_group_count"} | {m[0] for m in metric_defs}
    sort_target = request.sort_by or metric_defs[0][0]
    if sort_target not in allowed_sort_cols:
        raise ValidationError(
            f"sort_by target '{sort_target}' is not in the grouped projection.",
            details={"code": "INVALID_SORT_COLUMN", "allowed": sorted(allowed_sort_cols)},
        )

    group_select = [quote_ident(col) for col in group_cols]
    metric_select = [f"{expr} AS {quote_ident(alias)}" for alias, expr, _, _ in metric_defs]
    select_list = ", ".join([*group_select, "COUNT(*) AS _group_count", *metric_select])
    group_by_sql = ", ".join(quote_ident(col) for col in group_cols)
    order_dir = "ASC" if request.sort_order == "asc" else "DESC"
    order_sql = f"{quote_ident(sort_target)} {order_dir} NULLS LAST, _group_count DESC"

    total_rows_res = execute_duckdb_fetchall(
        conn,
        f"SELECT COUNT(*) FROM read_parquet(?) WHERE {where_sql}",  # noqa: S608
        [pq_arg, *filter_params],
        timeout_seconds=timeout,
    )
    matched_rows = int(total_rows_res[0][0]) if total_rows_res else 0

    group_count_res = execute_duckdb_fetchall(
        conn,
        f"SELECT COUNT(*) FROM (SELECT 1 FROM read_parquet(?) WHERE {where_sql} "  # noqa: S608
        f"GROUP BY {group_by_sql}) g",
        [pq_arg, *filter_params],
        timeout_seconds=timeout,
    )
    total_groups = int(group_count_res[0][0]) if group_count_res else 0

    grand_totals: dict[str, Any] = {"_group_count": matched_rows}
    additive_aliases = [
        alias
        for alias, _expr, fn, _col in metric_defs
        if fn
        in (AggregationFunction.SUM, AggregationFunction.COUNT, AggregationFunction.COUNT_DISTINCT)
    ]
    if matched_rows > 0:
        gt_exprs = [f"{expr} AS {quote_ident(alias)}" for alias, expr, _, _ in metric_defs]
        gt_row = execute_duckdb_fetchall(
            conn,
            f"SELECT {', '.join(gt_exprs)} FROM read_parquet(?) WHERE {where_sql}",  # noqa: S608
            [pq_arg, *filter_params],
            timeout_seconds=timeout,
        )[0]
        for idx, (alias, _, _, _) in enumerate(metric_defs):
            grand_totals[alias] = to_json_scalar(gt_row[idx])

    raw_rows = execute_duckdb_fetchall(
        conn,
        f"SELECT {select_list} FROM read_parquet(?) WHERE {where_sql} "  # noqa: S608
        f"GROUP BY {group_by_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?",
        [pq_arg, *filter_params, limit, request.offset],
        timeout_seconds=timeout,
    )

    out_cols = [*group_cols, "_group_count", *[m[0] for m in metric_defs]]
    formatted_rows: list[dict[str, Any]] = []
    for r in raw_rows:
        item = {out_cols[idx]: to_json_scalar(r[idx]) for idx in range(len(out_cols))}
        if request.include_percentage:
            item["_group_percentage"] = _safe_pct(item["_group_count"], matched_rows)
            for alias in additive_aliases:
                gt = grand_totals.get(alias)
                if isinstance(gt, int | float) and gt > 0:
                    item[f"{alias}_pct"] = _safe_pct(item[alias], gt)
        formatted_rows.append(item)

    warnings: list[str] = []
    truncated = total_groups > (request.offset + len(formatted_rows))
    if total_groups > limit:
        warnings.append(
            f"Query produced {total_groups} distinct groups; result page capped at {limit}."
        )

    return {
        "group_by": group_cols,
        "metrics": [
            {"alias": alias, "function": fn.value, "column": col}
            for alias, _, fn, col in metric_defs
        ],
        "matched_rows": matched_rows,
        "total_groups": total_groups,
        "limit": limit,
        "offset": request.offset,
        "truncated": truncated,
        "filter_rules_applied": rule_count,
        "grand_totals": grand_totals,
        "rows": formatted_rows,
        "warnings": warnings,
    }
