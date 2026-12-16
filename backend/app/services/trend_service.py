"""Time-series trend analysis engine using deterministic DuckDB date truncation."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import duckdb

from app.core.config import Settings
from app.core.exceptions import ValidationError
from app.schemas.analytics import TrendAnalysisRequest, TrendGranularity
from app.services.analytics_source import ColumnDescriptor
from app.services.filter_service import compile_filter_group
from app.utils.duckdb_helpers import (
    execute_duckdb_fetchall,
    quote_ident,
    quote_literal,
    to_json_scalar,
    validate_columns_exist,
)

_MAX_FILLED_PERIODS = 1000
_SAFE_ALIAS_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,79}$")


def _normalize_bound(value: date | datetime | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return value.astimezone(UTC).replace(tzinfo=None)
        return value
    return datetime(value.year, value.month, value.day)


def run_trend_analysis(
    conn: duckdb.DuckDBPyConnection,
    parquet_path: Path,
    by_name: dict[str, ColumnDescriptor],
    request: TrendAnalysisRequest,
    settings: Settings,
) -> dict[str, Any]:
    """Execute explicit time-bucketed aggregation over validated temporal and measure columns."""
    pq_arg = str(parquet_path)
    timeout = settings.ANALYTICS_QUERY_TIMEOUT_SECONDS
    warnings: list[str] = []

    required_cols = [request.date_column]
    if request.group_by_column:
        required_cols.append(request.group_by_column)
    for m in request.measures:
        if m.column:
            required_cols.append(m.column)
    validate_columns_exist(required_cols, by_name.keys())

    date_desc = by_name[request.date_column]
    if not date_desc.is_temporal:
        raise ValidationError(
            f"Trend analysis requires a DATE or DATETIME column; '{date_desc.name}' "
            f"has type '{date_desc.inferred_type}'.",
            details={"code": "INVALID_DATE_COLUMN", "column": date_desc.name},
        )

    start_dt = _normalize_bound(request.date_range_start)
    end_dt = _normalize_bound(request.date_range_end)
    if start_dt and end_dt and start_dt > end_dt:
        raise ValidationError(
            "date_range_start must be on or before date_range_end.",
            details={"code": "INVALID_DATE_RANGE"},
        )

    group_desc: ColumnDescriptor | None = None
    if request.group_by_column:
        if request.group_by_column == request.date_column:
            raise ValidationError("group_by_column cannot match date_column.")
        group_desc = by_name[request.group_by_column]

    seen_aliases: set[str] = {"period", "series_group", "observation_count"}
    measure_defs: list[tuple[str, str, str, str | None]] = []
    for idx, spec in enumerate(request.measures):
        alias = spec.alias or f"{spec.function.lower()}_{spec.column or 'rows'}"
        if not _SAFE_ALIAS_PATTERN.match(alias):
            raise ValidationError(f"Invalid measure alias '{alias}'.")
        if alias in seen_aliases:
            alias = f"{alias}_{idx}"
        seen_aliases.add(alias)

        if spec.function == "COUNT":
            expr = f"COUNT({quote_ident(spec.column)})" if spec.column else "COUNT(*)"
        elif spec.function == "COUNT_DISTINCT":
            assert spec.column is not None
            expr = f"COUNT(DISTINCT {quote_ident(spec.column)})"
        else:
            assert spec.column is not None
            m_desc = by_name[spec.column]
            if not m_desc.is_numeric:
                raise ValidationError(
                    f"Trend measure '{spec.function}' requires a numeric column; "
                    f"'{m_desc.name}' is '{m_desc.inferred_type}'.",
                    details={"code": "INCOMPATIBLE_MEASURE_TYPE", "column": m_desc.name},
                )
            if m_desc.is_identifier_like:
                raise ValidationError(
                    f"Measure '{spec.function}' cannot be evaluated on identifier column "
                    f"'{m_desc.name}'.",
                    details={"code": "IDENTIFIER_MEASURE_FORBIDDEN", "column": m_desc.name},
                )
            expr = f"{spec.function}({m_desc.numeric_expr()})"
        measure_defs.append((alias, expr, spec.function, spec.column))

    where_sql, filter_params, rule_count = compile_filter_group(request.filters, by_name, settings)
    ts_expr = date_desc.temporal_expr()
    raw_date_q = quote_ident(date_desc.name)

    health_row = execute_duckdb_fetchall(
        conn,
        f"SELECT COUNT(*), "  # noqa: S608
        f"COUNT({ts_expr}), "
        f"COALESCE(SUM(CASE WHEN {raw_date_q} IS NOT NULL AND ({ts_expr}) IS NULL "
        f"THEN 1 ELSE 0 END), 0), "
        f"COALESCE(SUM(CASE WHEN {raw_date_q} IS NULL THEN 1 ELSE 0 END), 0) "
        f"FROM read_parquet(?) WHERE {where_sql}",
        [pq_arg, *filter_params],
        timeout_seconds=timeout,
    )[0]
    matched_rows = int(health_row[0] or 0)
    valid_date_count = int(health_row[1] or 0)
    invalid_date_count = int(health_row[2] or 0)
    null_date_count = int(health_row[3] or 0)

    if invalid_date_count > 0:
        warnings.append(
            f"Excluded {invalid_date_count} row(s) whose '{date_desc.name}' value could not "
            "be parsed cleanly."
        )

    range_predicates = [where_sql, f"({ts_expr}) IS NOT NULL"]
    range_params = list(filter_params)
    if start_dt is not None:
        range_predicates.append(f"({ts_expr}) >= CAST(? AS TIMESTAMP)")
        range_params.append(start_dt.isoformat(sep=" "))
    if end_dt is not None:
        range_predicates.append(f"({ts_expr}) <= CAST(? AS TIMESTAMP)")
        range_params.append(end_dt.isoformat(sep=" "))
    combined_where = " AND ".join(range_predicates)

    granularity = request.granularity
    trunc_sql = f"CAST(DATE_TRUNC({quote_literal(granularity.value)}, {ts_expr}) AS TIMESTAMP)"

    if valid_date_count == 0 or matched_rows == 0:
        warnings.append("No valid date observations matched the active filters and range.")
        return {
            "date_column": date_desc.name,
            "granularity": granularity.value,
            "timezone_assumption": "naive_utc",
            "missing_periods_strategy": request.missing_periods,
            "matched_rows": matched_rows,
            "valid_date_count": valid_date_count,
            "invalid_date_count": invalid_date_count,
            "null_date_count": null_date_count,
            "filter_rules_applied": rule_count,
            "measures": [{"alias": a, "function": fn, "column": c} for a, _, fn, c in measure_defs],
            "group_by_column": request.group_by_column,
            "points": [],
            "warnings": warnings,
        }

    # If grouped by category, restrict series deterministically to top max_series categories
    selected_groups: list[str] | None = None
    group_where = combined_where
    group_params = list(range_params)
    if group_desc is not None:
        gq = quote_ident(group_desc.name)
        top_g_rows = execute_duckdb_fetchall(
            conn,
            f"SELECT COALESCE(CAST({gq} AS VARCHAR), '(Missing)') AS grp, COUNT(*) AS cnt "  # noqa: S608
            f"FROM read_parquet(?) WHERE {combined_where} GROUP BY grp "
            f"ORDER BY cnt DESC, grp ASC LIMIT ?",
            [pq_arg, *range_params, request.max_series],
            timeout_seconds=timeout,
        )
        selected_groups = [str(r[0]) for r in top_g_rows]
        if selected_groups:
            phs = ", ".join("?" for _ in selected_groups)
            group_where = (
                f"{combined_where} AND COALESCE(CAST({gq} AS VARCHAR), '(Missing)') IN ({phs})"
            )
            group_params.extend(selected_groups)

    measure_select = ", ".join(
        f"{expr} AS {quote_ident(alias)}" for alias, expr, _, _ in measure_defs
    )

    if group_desc is not None:
        gq = quote_ident(group_desc.name)
        rows = execute_duckdb_fetchall(
            conn,
            f"SELECT {trunc_sql} AS period, "  # noqa: S608
            f"COALESCE(CAST({gq} AS VARCHAR), '(Missing)') AS grp, "
            f"COUNT(*) AS obs_cnt, {measure_select} "
            f"FROM read_parquet(?) WHERE {group_where} "
            f"GROUP BY period, grp ORDER BY period ASC, grp ASC",
            [pq_arg, *group_params],
            timeout_seconds=timeout,
        )
    else:
        rows = execute_duckdb_fetchall(
            conn,
            f"SELECT {trunc_sql} AS period, COUNT(*) AS obs_cnt, {measure_select} "  # noqa: S608
            f"FROM read_parquet(?) WHERE {combined_where} "
            f"GROUP BY period ORDER BY period ASC",
            [pq_arg, *range_params],
            timeout_seconds=timeout,
        )

    if not rows:
        warnings.append("Zero records fell inside the specified date range.")
        return {
            "date_column": date_desc.name,
            "granularity": granularity.value,
            "timezone_assumption": "naive_utc",
            "missing_periods_strategy": request.missing_periods,
            "matched_rows": matched_rows,
            "valid_date_count": valid_date_count,
            "invalid_date_count": invalid_date_count,
            "null_date_count": null_date_count,
            "filter_rules_applied": rule_count,
            "measures": [{"alias": a, "function": fn, "column": c} for a, _, fn, c in measure_defs],
            "group_by_column": request.group_by_column,
            "points": [],
            "warnings": warnings,
        }

    # Build period points, optionally filling empty periods deterministically
    observed_map: dict[tuple[str, str | None], dict[str, Any]] = {}
    observed_periods_sorted: list[datetime] = []
    seen_periods: set[datetime] = set()
    for row in rows:
        p_dt: datetime = row[0]
        if p_dt not in seen_periods:
            seen_periods.add(p_dt)
            observed_periods_sorted.append(p_dt)
        p_iso = (
            p_dt.date().isoformat()
            if granularity != TrendGranularity.DAY
            else p_dt.date().isoformat()
        )
        if granularity in (
            TrendGranularity.DAY,
            TrendGranularity.WEEK,
            TrendGranularity.MONTH,
            TrendGranularity.QUARTER,
            TrendGranularity.YEAR,
        ):
            p_key = p_dt.date().isoformat()
        else:
            p_key = p_iso

        if group_desc is not None:
            grp_val = str(row[1])
            obs_cnt = int(row[2])
            vals = [to_json_scalar(row[3 + i]) for i in range(len(measure_defs))]
        else:
            grp_val = None
            obs_cnt = int(row[1])
            vals = [to_json_scalar(row[2 + i]) for i in range(len(measure_defs))]

        entry: dict[str, Any] = {
            "period": p_key,
            "observation_count": obs_cnt,
        }
        if grp_val is not None:
            entry["series_group"] = grp_val
        for idx, (alias, _, _, _) in enumerate(measure_defs):
            entry[alias] = vals[idx]
        observed_map[(p_key, grp_val)] = entry

    points: list[dict[str, Any]] = []
    if request.missing_periods == "omit":
        points = list(observed_map.values())
    else:
        min_p = observed_periods_sorted[0]
        max_p = observed_periods_sorted[-1]
        interval_sql = {
            TrendGranularity.DAY: "INTERVAL 1 DAY",
            TrendGranularity.WEEK: "INTERVAL 1 WEEK",
            TrendGranularity.MONTH: "INTERVAL 1 MONTH",
            TrendGranularity.QUARTER: "INTERVAL 3 MONTHS",
            TrendGranularity.YEAR: "INTERVAL 1 YEAR",
        }[granularity]
        spine_rows = execute_duckdb_fetchall(
            conn,
            f"SELECT gs FROM GENERATE_SERIES(CAST(? AS TIMESTAMP), "  # noqa: S608
            f"CAST(? AS TIMESTAMP), {interval_sql}) AS t(gs) "
            f"LIMIT {_MAX_FILLED_PERIODS + 1}",
            [min_p.isoformat(sep=" "), max_p.isoformat(sep=" ")],
            timeout_seconds=timeout,
        )
        if len(spine_rows) > _MAX_FILLED_PERIODS:
            warnings.append(
                f"Date span exceeded {_MAX_FILLED_PERIODS} buckets; falling back to observed "
                "periods only."
            )
            points = list(observed_map.values())
        else:
            groups_to_fill = selected_groups if (group_desc and selected_groups) else [None]
            fill_val = 0 if request.missing_periods == "zero" else None
            for (p_dt,) in spine_rows:
                p_key = p_dt.date().isoformat()
                for grp_val in groups_to_fill:
                    existing = observed_map.get((p_key, grp_val))
                    if existing is not None:
                        points.append(existing)
                    else:
                        empty_entry: dict[str, Any] = {
                            "period": p_key,
                            "observation_count": 0,
                        }
                        if grp_val is not None:
                            empty_entry["series_group"] = grp_val
                        for alias, _, _, _ in measure_defs:
                            empty_entry[alias] = fill_val
                        points.append(empty_entry)

    return {
        "date_column": date_desc.name,
        "granularity": granularity.value,
        "timezone_assumption": "naive_utc",
        "missing_periods_strategy": request.missing_periods,
        "matched_rows": matched_rows,
        "valid_date_count": valid_date_count,
        "invalid_date_count": invalid_date_count,
        "null_date_count": null_date_count,
        "filter_rules_applied": rule_count,
        "measures": [{"alias": a, "function": fn, "column": c} for a, _, fn, c in measure_defs],
        "group_by_column": request.group_by_column,
        "points": points,
        "warnings": warnings,
    }
