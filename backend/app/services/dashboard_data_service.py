"""Widget data execution engine delegating to Phase 5 analytical services."""

from __future__ import annotations

import copy
import hashlib
import json
import threading
import time
import uuid
from collections import OrderedDict
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import ConflictError, ForbiddenError, ValidationError
from app.models.enums import ChartType, DatasetStatus, QualitySeverity, WidgetType
from app.repositories.profiling_repository import ProfilingRepository
from app.schemas.analytics import (
    AggregationMetricSpec,
    CorrelationAnalysisRequest,
    DistributionAnalysisRequest,
    FilterGroup,
    FilterOperator,
    FilterRule,
    GroupedAggregationRequest,
    TrendAnalysisRequest,
    TrendMeasureSpec,
)
from app.services.aggregation_service import _build_metric_sql, run_grouped_aggregation
from app.services.analytics_source import (
    ColumnDescriptor,
    inspect_parquet_descriptors,
    resolve_analytical_source,
    resolve_pinned_source_for_share,
)
from app.services.correlation_service import run_correlation_analysis
from app.services.distribution_service import run_distribution_analysis
from app.services.filter_service import compile_filter_group
from app.services.permission_service import ActorIdentity, ProjectPermission
from app.services.trend_service import run_trend_analysis
from app.storage.base import StorageBackend
from app.utils.duckdb_helpers import (
    duckdb_connection,
    execute_duckdb_fetchall,
    materialized_storage_file,
    quote_ident,
    to_json_scalar,
    validate_columns_exist,
)

_MAX_CACHE_ENTRIES = 128
_CACHE_LOCK = threading.Lock()
_WIDGET_DATA_CACHE: OrderedDict[str, dict[str, Any]] = OrderedDict()

_SEVERITY_RANK: dict[str, int] = {
    QualitySeverity.CRITICAL.value: 0,
    QualitySeverity.HIGH.value: 1,
    QualitySeverity.MEDIUM.value: 2,
    QualitySeverity.LOW.value: 3,
    QualitySeverity.INFO.value: 4,
}


def clear_widget_data_cache() -> None:
    """Clear the process-local widget response cache (used in tests)."""
    with _CACHE_LOCK:
        _WIDGET_DATA_CACHE.clear()


def _collect_filter_columns(group: FilterGroup, out: set[str]) -> None:
    for item in group.conditions:
        if isinstance(item, FilterGroup):
            _collect_filter_columns(item, out)
        else:
            out.add(item.column)


def _merge_widget_filters(
    *,
    widget_id: uuid.UUID | None,
    widget_filters_raw: dict[str, Any] | None,
    dashboard_default_filters: list[dict[str, Any]],
    dashboard_filter_overrides: dict[str, Any],
    runtime_filters: FilterGroup | None,
    allowed_filter_columns: list[str],
    dataset_id: uuid.UUID,
    descriptors_by_name: dict[str, ColumnDescriptor],
    settings: Settings,
) -> tuple[FilterGroup | None, dict[str, Any], list[str]]:
    """Combine widget filters, mapped dashboard filters, and validated runtime filters."""
    warnings: list[str] = []
    combined_conditions: list[FilterGroup | FilterRule] = []
    mapped_columns: set[str] = set()
    applied_dashboard_filters: list[dict[str, Any]] = []
    ignored_dashboard_filters: list[str] = []

    if widget_filters_raw is not None:
        combined_conditions.append(FilterGroup.model_validate(widget_filters_raw))

    ds_str = str(dataset_id)
    w_str = str(widget_id) if widget_id is not None else None
    for spec in dashboard_default_filters:
        filter_id = str(spec["filter_id"])
        target_wids = spec.get("target_widget_ids")
        if target_wids is not None and (
            w_str is None or w_str not in [str(x) for x in target_wids]
        ):
            ignored_dashboard_filters.append(filter_id)
            continue

        mappings = spec.get("mappings") or []
        match = next((m for m in mappings if str(m.get("dataset_id")) == ds_str), None)
        if match is None:
            ignored_dashboard_filters.append(filter_id)
            continue

        col_name = str(match["column"])
        if col_name not in descriptors_by_name:
            ignored_dashboard_filters.append(filter_id)
            warnings.append(
                f"Dashboard filter '{filter_id}' skipped: column '{col_name}' missing from "
                "widget dataset source."
            )
            continue

        mapped_columns.add(col_name)
        op = FilterOperator(spec["operator"])
        allowed_ops = [
            FilterOperator(item) for item in (spec.get("allowed_operators") or [op.value])
        ]
        val = spec.get("default_value")
        vals = spec.get("default_values")

        if filter_id in dashboard_filter_overrides:
            if not spec.get("allow_runtime_override", True):
                raise ValidationError(
                    f"Dashboard filter '{filter_id}' does not permit runtime overrides.",
                    details={"code": "RUNTIME_FILTER_OVERRIDE_FORBIDDEN", "filter_id": filter_id},
                )
            override_payload = dashboard_filter_overrides[filter_id]
            if isinstance(override_payload, dict) and (
                "value" in override_payload
                or "values" in override_payload
                or "operator" in override_payload
            ):
                if override_payload.get("operator"):
                    req_op = FilterOperator(str(override_payload["operator"]))
                    if req_op not in allowed_ops:
                        raise ValidationError(
                            f"Operator '{req_op.value}' is not permitted for dashboard filter "
                            f"'{filter_id}'.",
                            details={
                                "code": "INVALID_FILTER_MAPPING",
                                "filter_id": filter_id,
                            },
                        )
                    op = req_op
                if "value" in override_payload or "values" in override_payload:
                    val = override_payload.get("value")
                    vals = override_payload.get("values")
            elif isinstance(override_payload, list):
                vals = override_payload
                val = None
            else:
                val = override_payload
                vals = None

        if (
            val is None
            and not vals
            and op not in (FilterOperator.IS_NULL, FilterOperator.IS_NOT_NULL)
        ):
            continue

        rule = FilterRule(column=col_name, operator=op, value=val, values=vals)
        combined_conditions.append(rule)
        applied_dashboard_filters.append(
            {"filter_id": filter_id, "column": col_name, "operator": op.value}
        )

    if ignored_dashboard_filters:
        warnings.append(
            f"Dashboard filter(s) not mapped to this widget's dataset and ignored: "
            f"{', '.join(ignored_dashboard_filters)}."
        )

    if runtime_filters is not None:
        requested_cols: set[str] = set()
        _collect_filter_columns(runtime_filters, requested_cols)
        if len(requested_cols) > settings.DASHBOARD_MAX_RUNTIME_FILTERS:
            raise ValidationError(
                "Runtime filter references exceed maximum of "
                f"{settings.DASHBOARD_MAX_RUNTIME_FILTERS}.",
                details={"code": "TOO_MANY_RUNTIME_FILTERS"},
            )
        permitted = set(allowed_filter_columns) | mapped_columns
        disallowed = sorted(requested_cols - permitted)
        if disallowed:
            raise ValidationError(
                f"Column(s) not permitted for runtime filtering on this widget: "
                f"{', '.join(disallowed)}.",
                details={
                    "code": "RUNTIME_FILTER_COLUMN_NOT_ALLOWED",
                    "columns": disallowed,
                    "allowed_columns": sorted(permitted),
                },
            )
        combined_conditions.append(runtime_filters)

    if not combined_conditions:
        return (
            None,
            {
                "widget_filters_active": widget_filters_raw is not None,
                "dashboard_filters_applied": applied_dashboard_filters,
                "ignored_dashboard_filters": ignored_dashboard_filters,
                "runtime_filters_active": runtime_filters is not None,
            },
            warnings,
        )

    merged = (
        combined_conditions[0]
        if len(combined_conditions) == 1 and isinstance(combined_conditions[0], FilterGroup)
        else FilterGroup(logic="AND", conditions=combined_conditions)
    )
    return (
        merged,
        {
            "widget_filters_active": widget_filters_raw is not None,
            "dashboard_filters_applied": applied_dashboard_filters,
            "ignored_dashboard_filters": ignored_dashboard_filters,
            "runtime_filters_active": runtime_filters is not None,
        },
        warnings,
    )


def execute_widget_data(
    db: Session,
    actor: ActorIdentity | None,
    settings: Settings,
    storage: StorageBackend,
    *,
    dashboard_id: uuid.UUID | None,
    widget_id: uuid.UUID | None,
    project_id: uuid.UUID,
    workspace_id: uuid.UUID,
    title: str,
    widget_type: WidgetType,
    chart_type: ChartType | None,
    dataset_id: uuid.UUID | None,
    dataset_version_id: uuid.UUID | None,
    cleaning_run_id: uuid.UUID | None,
    expected_source_checksum: str | None,
    configuration: dict[str, Any],
    data_source_config: dict[str, Any],
    dashboard_default_filters: list[dict[str, Any]],
    dashboard_filter_overrides: dict[str, Any] | None = None,
    runtime_filters: FilterGroup | None = None,
    page: int = 1,
    page_size: int | None = None,
    use_cache: bool = True,
    verified_share_scope: tuple[uuid.UUID, uuid.UUID] | None = None,
) -> dict[str, Any]:
    """Resolve widget source, check freshness, compile filters, and compute Phase 5 data."""
    t0 = time.perf_counter()
    overrides = dashboard_filter_overrides or {}

    if widget_type == WidgetType.TEXT and dataset_id is None:
        return {
            "dashboard_id": dashboard_id,
            "widget_id": widget_id,
            "title": title,
            "widget_type": widget_type,
            "chart_type": None,
            "data_schema": {"fields": [{"name": "content", "type": "TEXT"}]},
            "labels": [],
            "series": [],
            "values": [],
            "rows": [],
            "metadata": {"content": configuration.get("content", ""), "summary_bindings": []},
            "source_info": {"source_kind": "static"},
            "applied_filters": {"dashboard_filters_applied": []},
            "warnings": [],
            "execution_metadata": {
                "cached": False,
                "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            },
        }

    assert dataset_id is not None and dataset_version_id is not None
    if verified_share_scope is not None:
        share_ws_id, share_proj_id = verified_share_scope
        if share_ws_id != workspace_id or share_proj_id != project_id:
            raise ForbiddenError("Share token does not permit access to this dashboard scope.")
        source = resolve_pinned_source_for_share(
            db,
            storage,
            expected_workspace_id=share_ws_id,
            expected_project_id=share_proj_id,
            dataset_id=dataset_id,
            version_id=dataset_version_id,
            cleaning_run_id=cleaning_run_id,
        )
    else:
        assert actor is not None
        source = resolve_analytical_source(
            db,
            actor,
            storage,
            dataset_id=dataset_id,
            version_id=dataset_version_id,
            cleaning_run_id=cleaning_run_id,
            permission=ProjectPermission.INSPECT_DATA,
        )
    if source.project_id != project_id or source.workspace_id != workspace_id:
        raise ForbiddenError("Widget source dataset is outside the dashboard's project scope.")

    if expected_source_checksum and expected_source_checksum != source.source_checksum_sha256:
        raise ConflictError(
            "Underlying dataset source checksum changed since this widget was configured; "
            "review or update the widget source before reading data.",
            details={
                "code": "SOURCE_CHECKSUM_MISMATCH",
                "expected_checksum": expected_source_checksum,
                "actual_checksum": source.source_checksum_sha256,
            },
        )

    source_info: dict[str, Any] = {
        "dataset_id": str(source.dataset.id),
        "dataset_name": source.dataset.name,
        "dataset_status": source.dataset.status.value,
        "dataset_archived": source.dataset.status == DatasetStatus.ARCHIVED,
        "dataset_version_id": str(source.version.id),
        "version_number": source.version.version_number,
        "cleaning_run_id": str(source.cleaning_run.id) if source.cleaning_run else None,
        "source_kind": source.source_kind,
        "source_checksum_sha256": source.source_checksum_sha256,
    }
    extra_warnings: list[str] = []
    if source.dataset.status == DatasetStatus.ARCHIVED:
        extra_warnings.append(
            "Source dataset is archived; displaying snapshot from immutable historical artifacts."
        )

    # Quality widget reads Phase 4 DatasetProfile directly without scanning Parquet
    if widget_type == WidgetType.QUALITY:
        profile = ProfilingRepository.get_profile_by_version(
            db,
            workspace_id=source.workspace_id,
            project_id=source.project_id,
            dataset_id=source.dataset.id,
            version_id=source.version.id,
        )
        min_sev = str(configuration.get("min_severity", "INFO"))
        max_issues = int(configuration.get("max_issues", 10))
        min_rank = _SEVERITY_RANK.get(min_sev, 4)

        if profile is None:
            return {
                "dashboard_id": dashboard_id,
                "widget_id": widget_id,
                "title": title,
                "widget_type": widget_type,
                "chart_type": None,
                "data_schema": {"fields": []},
                "labels": [],
                "series": [],
                "values": [],
                "rows": [],
                "metadata": {"profile_available": False},
                "source_info": source_info,
                "applied_filters": {},
                "warnings": [
                    *extra_warnings,
                    "Data quality profile has not been computed for this dataset version yet.",
                ],
                "execution_metadata": {
                    "cached": False,
                    "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                },
            }

        filtered_issues = [
            i
            for i in (profile.quality_issues or [])
            if _SEVERITY_RANK.get(str(i.get("severity", "INFO")), 4) <= min_rank
        ][:max_issues]
        sev_counts: dict[str, int] = {}
        for issue in profile.quality_issues or []:
            s = str(issue.get("severity", "INFO"))
            sev_counts[s] = sev_counts.get(s, 0) + 1

        return {
            "dashboard_id": dashboard_id,
            "widget_id": widget_id,
            "title": title,
            "widget_type": widget_type,
            "chart_type": None,
            "data_schema": {
                "fields": [
                    {"name": "issue_code", "type": "TEXT"},
                    {"name": "severity", "type": "TEXT"},
                    {"name": "column_name", "type": "TEXT"},
                    {"name": "affected_row_count", "type": "INTEGER"},
                    {"name": "affected_percentage", "type": "DECIMAL"},
                ]
            },
            "labels": list(sev_counts.keys()),
            "series": [{"name": "issue_count", "data": list(sev_counts.values())}],
            "values": [profile.issue_count],
            "rows": filtered_issues,
            "metadata": {
                "profile_available": True,
                "profile_id": str(profile.id),
                "total_rows": profile.total_rows,
                "total_columns": profile.total_columns,
                "missing_percentage": profile.missing_percentage,
                "duplicate_rows": profile.duplicate_rows,
                "columns_with_issues": profile.columns_with_issues,
                "total_issues": profile.issue_count,
                "severity_counts": sev_counts,
            },
            "source_info": source_info,
            "applied_filters": {"min_severity": min_sev},
            "warnings": extra_warnings,
            "execution_metadata": {
                "cached": False,
                "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            },
        }

    # Check bounded cache key BEFORE opening Parquet when cacheable
    allowed_cols = list(data_source_config.get("allowed_filter_columns") or [])
    cache_payload = json.dumps(
        {
            "workspace_id": str(source.workspace_id),
            "project_id": str(source.project_id),
            "dashboard_id": str(dashboard_id) if dashboard_id else None,
            "widget_id": str(widget_id) if widget_id else None,
            "dataset_version_id": str(source.version.id),
            "cleaning_run_id": str(source.cleaning_run.id) if source.cleaning_run else None,
            "source_checksum": source.source_checksum_sha256,
            "dataset_status": source.dataset.status.value,
            "dataset_name": source.dataset.name,
            "widget_type": widget_type.value,
            "chart_type": chart_type.value if chart_type else None,
            "configuration": configuration,
            "default_filters": dashboard_default_filters,
            "overrides": overrides,
            "runtime_filters": runtime_filters.model_dump(mode="json") if runtime_filters else None,
            "page": page,
            "page_size": page_size,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    cache_key = hashlib.sha256(cache_payload).hexdigest()

    if use_cache:
        with _CACHE_LOCK:
            cached = _WIDGET_DATA_CACHE.get(cache_key)
            if cached is not None:
                _WIDGET_DATA_CACHE.move_to_end(cache_key)
                cloned = copy.deepcopy(cached)
                cloned["execution_metadata"] = {
                    **cloned["execution_metadata"],
                    "cached": True,
                }
                return cloned

    with (
        materialized_storage_file(storage, source.storage_key, settings.CSV_TEMP_DIR) as pq_path,
        duckdb_connection(settings.CSV_TEMP_DIR) as conn,
    ):
        descriptors, by_name = inspect_parquet_descriptors(conn, pq_path, source.schema_columns_raw)

        merged_filters, applied_info, filter_warnings = _merge_widget_filters(
            widget_id=widget_id,
            widget_filters_raw=configuration.get("filters"),
            dashboard_default_filters=dashboard_default_filters,
            dashboard_filter_overrides=overrides,
            runtime_filters=runtime_filters,
            allowed_filter_columns=allowed_cols,
            dataset_id=source.dataset.id,
            descriptors_by_name=by_name,
            settings=settings,
        )
        all_warnings = [*extra_warnings, *filter_warnings]

        result_payload = _compute_widget_payload(
            conn=conn,
            parquet_path=pq_path,
            descriptors=descriptors,
            by_name=by_name,
            widget_type=widget_type,
            chart_type=chart_type,
            configuration=configuration,
            merged_filters=merged_filters,
            page=page,
            page_size=page_size,
            settings=settings,
            extra_warnings=all_warnings,
        )

    full_response = {
        "dashboard_id": dashboard_id,
        "widget_id": widget_id,
        "title": title,
        "widget_type": widget_type,
        "chart_type": chart_type,
        "data_schema": result_payload["data_schema"],
        "labels": result_payload.get("labels", []),
        "series": result_payload.get("series", []),
        "values": result_payload.get("values", []),
        "rows": result_payload.get("rows", []),
        "metadata": result_payload.get("metadata", {}),
        "source_info": source_info,
        "applied_filters": applied_info,
        "warnings": result_payload.get("warnings", []),
        "execution_metadata": {
            "cached": False,
            "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        },
    }

    if use_cache:
        with _CACHE_LOCK:
            _WIDGET_DATA_CACHE[cache_key] = copy.deepcopy(full_response)
            _WIDGET_DATA_CACHE.move_to_end(cache_key)
            while len(_WIDGET_DATA_CACHE) > _MAX_CACHE_ENTRIES:
                _WIDGET_DATA_CACHE.popitem(last=False)

    return full_response


def _compute_widget_payload(
    *,
    conn: Any,
    parquet_path: Any,
    descriptors: list[ColumnDescriptor],
    by_name: dict[str, ColumnDescriptor],
    widget_type: WidgetType,
    chart_type: ChartType | None,
    configuration: dict[str, Any],
    merged_filters: FilterGroup | None,
    page: int,
    page_size: int | None,
    settings: Settings,
    extra_warnings: list[str],
) -> dict[str, Any]:
    pq_arg = str(parquet_path)
    timeout = settings.ANALYTICS_QUERY_TIMEOUT_SECONDS
    where_sql, filter_params, _ = compile_filter_group(merged_filters, by_name, settings)

    if widget_type == WidgetType.KPI:
        metric = AggregationMetricSpec.model_validate(configuration["metric"])
        expr, _ = _build_metric_sql(metric.function, metric.column, by_name)
        alias = metric.alias or f"{metric.function.value.lower()}_{metric.column or 'rows'}"
        row = execute_duckdb_fetchall(
            conn,
            f"SELECT COUNT(*), {expr} FROM read_parquet(?) WHERE {where_sql}",  # noqa: S608
            [pq_arg, *filter_params],
            timeout_seconds=timeout,
        )[0]
        matched_rows = int(row[0] or 0)
        kpi_val = to_json_scalar(row[1])
        comp_meta: dict[str, Any] | None = None
        comp_cfg = configuration.get("comparison")
        if comp_cfg and kpi_val is not None and isinstance(kpi_val, int | float):
            if comp_cfg.get("mode") == "fixed_target" and comp_cfg.get("target_value") is not None:
                target = float(comp_cfg["target_value"])
                delta = round(float(kpi_val) - target, 6)
                pct_delta = round((delta / target) * 100.0, 2) if target != 0 else None
                comp_meta = {
                    "mode": "fixed_target",
                    "target_value": target,
                    "delta": delta,
                    "percentage_delta": pct_delta,
                }
            elif comp_cfg.get("mode") == "previous_period" and comp_cfg.get("date_column"):
                fn_trend = (
                    metric.function.value
                    if metric.function.value
                    in ("COUNT", "COUNT_DISTINCT", "SUM", "AVG", "MIN", "MAX", "MEDIAN")
                    else "COUNT"
                )
                tr = run_trend_analysis(
                    conn,
                    parquet_path,
                    by_name,
                    TrendAnalysisRequest(
                        date_column=comp_cfg["date_column"],
                        granularity=comp_cfg.get("granularity", "month"),
                        measures=[
                            TrendMeasureSpec(column=metric.column, function=fn_trend, alias=alias)
                        ],
                        filters=merged_filters,
                    ),
                    settings,
                )
                pts = tr["points"]
                if len(pts) >= 2:
                    cur_v = pts[-1].get(alias)
                    prev_v = pts[-2].get(alias)
                    if isinstance(cur_v, int | float) and isinstance(prev_v, int | float):
                        delta = round(float(cur_v) - float(prev_v), 6)
                        pct_delta = round((delta / prev_v) * 100.0, 2) if prev_v != 0 else None
                        comp_meta = {
                            "mode": "previous_period",
                            "current_period": pts[-1]["period"],
                            "previous_period": pts[-2]["period"],
                            "current_value": cur_v,
                            "previous_value": prev_v,
                            "delta": delta,
                            "percentage_delta": pct_delta,
                        }

        return {
            "data_schema": {"fields": [{"name": alias, "type": "DECIMAL"}]},
            "labels": [alias],
            "values": [kpi_val],
            "series": [{"name": alias, "data": [kpi_val]}],
            "metadata": {
                "matched_rows": matched_rows,
                "function": metric.function.value,
                "column": metric.column,
                "number_format": configuration.get("number_format", "number"),
                "comparison": comp_meta,
            },
            "warnings": extra_warnings,
        }

    if widget_type == WidgetType.TABLE:
        cols: list[str] = list(configuration["columns"])
        validate_columns_exist(cols, by_name.keys())
        eff_page_size = min(
            int(page_size or configuration.get("page_size", 20)),
            settings.DASHBOARD_MAX_TABLE_ROWS,
        )
        eff_page = max(1, page)
        offset = (eff_page - 1) * eff_page_size

        sort_by = configuration.get("sort_by")
        sort_order = "DESC" if configuration.get("sort_order") == "desc" else "ASC"
        order_clause = ""
        if sort_by and sort_by in by_name:
            order_clause = f" ORDER BY {quote_ident(sort_by)} {sort_order} NULLS LAST"

        cnt_row = execute_duckdb_fetchall(
            conn,
            f"SELECT COUNT(*) FROM read_parquet(?) WHERE {where_sql}",  # noqa: S608
            [pq_arg, *filter_params],
            timeout_seconds=timeout,
        )[0]
        total_rows = int(cnt_row[0] or 0)

        cols_sql = ", ".join(quote_ident(c) for c in cols)
        raw_rows = execute_duckdb_fetchall(
            conn,
            f"SELECT {cols_sql} FROM read_parquet(?) WHERE {where_sql}"  # noqa: S608
            f"{order_clause} LIMIT ? OFFSET ?",
            [pq_arg, *filter_params, eff_page_size, offset],
            timeout_seconds=timeout,
        )
        formatted_rows = [
            {cols[idx]: to_json_scalar(r[idx]) for idx in range(len(cols))} for r in raw_rows
        ]
        schema_fields = [{"name": c, "type": by_name[c].inferred_type} for c in cols]
        return {
            "data_schema": {"fields": schema_fields},
            "rows": formatted_rows,
            "metadata": {
                "page": eff_page,
                "page_size": eff_page_size,
                "total_rows": total_rows,
                "sort_by": sort_by,
                "sort_order": sort_order.lower(),
            },
            "warnings": extra_warnings,
        }

    if widget_type == WidgetType.TEXT:
        bindings_out: list[dict[str, Any]] = []
        for b in configuration.get("summary_bindings", []):
            expr, _ = _build_metric_sql(b["function"], b.get("column"), by_name)
            row = execute_duckdb_fetchall(
                conn,
                f"SELECT {expr} FROM read_parquet(?) WHERE {where_sql}",  # noqa: S608
                [pq_arg, *filter_params],
                timeout_seconds=timeout,
            )[0]
            bindings_out.append({"label": b["label"], "value": to_json_scalar(row[0])})
        return {
            "data_schema": {"fields": [{"name": "content", "type": "TEXT"}]},
            "metadata": {
                "content": configuration.get("content", ""),
                "summary_bindings": bindings_out,
            },
            "warnings": extra_warnings,
        }

    # Chart widgets
    if chart_type == ChartType.BAR:
        dim = configuration["dimension_column"]
        series_col = configuration.get("series_column")
        group_cols = [dim, series_col] if series_col else [dim]
        measures = [AggregationMetricSpec.model_validate(m) for m in configuration["measures"]]
        agg = run_grouped_aggregation(
            conn,
            parquet_path,
            by_name,
            GroupedAggregationRequest(
                group_by=group_cols,
                metrics=measures,
                filters=merged_filters,
                sort_by=configuration.get("sort_by"),
                sort_order=configuration.get("sort_order", "desc"),
                limit=int(configuration.get("limit", 15)),
            ),
            settings,
        )
        metric_aliases = [m["alias"] for m in agg["metrics"]]
        if series_col:
            # Pivot grouped rows cleanly into labels + per-series aligned data
            x_labels = list(dict.fromkeys(str(r[dim]) for r in agg["rows"]))
            series_names = list(dict.fromkeys(str(r[series_col]) for r in agg["rows"]))
            primary = metric_aliases[0]
            lookup = {(str(r[dim]), str(r[series_col])): r.get(primary) for r in agg["rows"]}
            series_out = [
                {"name": s_name, "data": [lookup.get((xl, s_name), 0) for xl in x_labels]}
                for s_name in series_names
            ]
        else:
            x_labels = [str(r[dim]) for r in agg["rows"]]
            series_out = [
                {"name": alias, "data": [r.get(alias) for r in agg["rows"]]}
                for alias in metric_aliases
            ]
        return {
            "data_schema": {
                "dimension": dim,
                "series_column": series_col,
                "metrics": agg["metrics"],
            },
            "labels": x_labels,
            "series": series_out,
            "values": series_out[0]["data"] if series_out else [],
            "rows": agg["rows"],
            "metadata": {
                "variant": configuration.get("variant", "vertical"),
                "matched_rows": agg["matched_rows"],
                "total_groups": agg["total_groups"],
                "truncated": agg["truncated"],
            },
            "warnings": [*extra_warnings, *agg["warnings"]],
        }

    if chart_type in (ChartType.LINE, ChartType.AREA):
        if configuration.get("mode", "time_series") == "time_series":
            t_measures = [
                TrendMeasureSpec(
                    column=m.get("column"),
                    function=m["function"],
                    alias=m.get("alias"),
                )
                for m in configuration["measures"]
            ]
            tr = run_trend_analysis(
                conn,
                parquet_path,
                by_name,
                TrendAnalysisRequest(
                    date_column=configuration["date_column"],
                    granularity=configuration.get("granularity", "month"),
                    measures=t_measures,
                    group_by_column=configuration.get("group_by_column"),
                    missing_periods=configuration.get("missing_periods", "omit"),
                    filters=merged_filters,
                ),
                settings,
            )
            aliases = [m["alias"] for m in tr["measures"]]
            if tr.get("group_by_column"):
                labels = list(dict.fromkeys(p["period"] for p in tr["points"]))
                groups = list(dict.fromkeys(p["series_group"] for p in tr["points"]))
                primary = aliases[0]
                lookup = {(p["period"], p["series_group"]): p.get(primary) for p in tr["points"]}
                series_out = [
                    {"name": g, "data": [lookup.get((lb, g)) for lb in labels]} for g in groups
                ]
            else:
                labels = [p["period"] for p in tr["points"]]
                series_out = [
                    {"name": alias, "data": [p.get(alias) for p in tr["points"]]}
                    for alias in aliases
                ]
            return {
                "data_schema": {
                    "mode": "time_series",
                    "date_column": tr["date_column"],
                    "granularity": tr["granularity"],
                    "measures": tr["measures"],
                },
                "labels": labels,
                "series": series_out,
                "values": series_out[0]["data"] if series_out else [],
                "rows": tr["points"],
                "metadata": {
                    "timezone_assumption": tr["timezone_assumption"],
                    "matched_rows": tr["matched_rows"],
                    "valid_date_count": tr["valid_date_count"],
                    "invalid_date_count": tr["invalid_date_count"],
                },
                "warnings": [*extra_warnings, *tr["warnings"]],
            }

        dim = configuration["dimension_column"]
        measures = [AggregationMetricSpec.model_validate(m) for m in configuration["measures"]]
        agg = run_grouped_aggregation(
            conn,
            parquet_path,
            by_name,
            GroupedAggregationRequest(
                group_by=[dim],
                metrics=measures,
                filters=merged_filters,
                sort_by=dim,
                sort_order="asc",
                limit=int(configuration.get("limit", 50)),
            ),
            settings,
        )
        labels = [str(r[dim]) for r in agg["rows"]]
        aliases = [m["alias"] for m in agg["metrics"]]
        series_out = [
            {"name": alias, "data": [r.get(alias) for r in agg["rows"]]} for alias in aliases
        ]
        return {
            "data_schema": {"mode": "category", "dimension": dim, "metrics": agg["metrics"]},
            "labels": labels,
            "series": series_out,
            "values": series_out[0]["data"] if series_out else [],
            "rows": agg["rows"],
            "metadata": {"matched_rows": agg["matched_rows"], "total_groups": agg["total_groups"]},
            "warnings": [*extra_warnings, *agg["warnings"]],
        }

    if chart_type in (ChartType.PIE, ChartType.DONUT):
        dim = configuration["dimension_column"]
        measure = AggregationMetricSpec.model_validate(configuration["measure"])
        max_slices = int(configuration.get("max_slices", 8))
        agg = run_grouped_aggregation(
            conn,
            parquet_path,
            by_name,
            GroupedAggregationRequest(
                group_by=[dim],
                metrics=[measure],
                filters=merged_filters,
                sort_order="desc",
                limit=max_slices + 20,
            ),
            settings,
        )
        alias = agg["metrics"][0]["alias"]
        top_rows = agg["rows"][:max_slices]
        other_rows = agg["rows"][max_slices:]
        labels = [str(r[dim]) for r in top_rows]
        vals = [r.get(alias) for r in top_rows]
        if other_rows and configuration.get("group_other_slices", True):
            other_sum = sum(float(r.get(alias) or 0) for r in other_rows)
            labels.append("Other")
            vals.append(round(other_sum, 6))
        return {
            "data_schema": {"dimension": dim, "measure": agg["metrics"][0]},
            "labels": labels,
            "series": [{"name": alias, "data": vals}],
            "values": vals,
            "rows": agg["rows"][:max_slices],
            "metadata": {"matched_rows": agg["matched_rows"], "total_groups": agg["total_groups"]},
            "warnings": [*extra_warnings, *agg["warnings"]],
        }

    if chart_type == ChartType.HISTOGRAM:
        dist = run_distribution_analysis(
            conn,
            parquet_path,
            descriptors,
            by_name,
            DistributionAnalysisRequest(
                column=configuration["column"],
                bins=int(configuration.get("bins", 10)),
                filters=merged_filters,
            ),
            settings,
        )
        num_info = dist["numeric"] or {"bins": []}
        bins_list = num_info.get("bins", [])
        labels = [f"{b['lower_bound']}–{b['upper_bound']}" for b in bins_list]
        counts = [b["count"] for b in bins_list]
        return {
            "data_schema": {"column": configuration["column"], "kind": "histogram"},
            "labels": labels,
            "series": [{"name": "count", "data": counts}],
            "values": counts,
            "rows": bins_list,
            "metadata": {
                "valid_count": num_info.get("valid_count", 0),
                "min": num_info.get("min"),
                "max": num_info.get("max"),
                "mean": num_info.get("mean"),
                "median": num_info.get("median"),
                "quantiles": num_info.get("quantiles", {}),
            },
            "warnings": [*extra_warnings, *dist["warnings"]],
        }

    if chart_type == ChartType.SCATTER:
        xc = configuration["x_column"]
        yc = configuration["y_column"]
        cc = configuration.get("color_by_column")
        limit = min(int(configuration.get("limit", 250)), settings.DASHBOARD_MAX_SCATTER_POINTS)
        x_expr = by_name[xc].numeric_expr()
        y_expr = by_name[yc].numeric_expr()

        corr_row = execute_duckdb_fetchall(
            conn,
            f"SELECT COUNT(*), CORR(vx, vy) FROM ("  # noqa: S608
            f"SELECT {x_expr} AS vx, {y_expr} AS vy FROM read_parquet(?) "
            f"WHERE {where_sql}) sub WHERE vx IS NOT NULL AND vy IS NOT NULL",
            [pq_arg, *filter_params],
            timeout_seconds=timeout,
        )[0]
        total_valid = int(corr_row[0] or 0)
        pear_r = to_json_scalar(corr_row[1])

        if cc:
            c_sql = f", CAST({quote_ident(cc)} AS VARCHAR) AS grp"
        else:
            c_sql = ""
        pt_rows = execute_duckdb_fetchall(
            conn,
            f"SELECT {x_expr} AS vx, {y_expr} AS vy{c_sql} "  # noqa: S608
            f"FROM read_parquet(?) "
            f"WHERE {where_sql} AND ({x_expr}) IS NOT NULL AND ({y_expr}) IS NOT NULL "
            f"LIMIT ?",
            [pq_arg, *filter_params, limit],
            timeout_seconds=timeout,
        )
        points = []
        for r in pt_rows:
            pt: dict[str, Any] = {"x": to_json_scalar(r[0]), "y": to_json_scalar(r[1])}
            if cc:
                pt["group"] = None if r[2] is None else str(r[2])
            points.append(pt)

        scatter_warnings = list(extra_warnings)
        if total_valid > limit:
            scatter_warnings.append(
                f"Scatter points bounded to {limit} of {total_valid} valid observations."
            )
        return {
            "data_schema": {"x_column": xc, "y_column": yc, "color_by_column": cc},
            "labels": [],
            "series": [{"name": f"{yc} vs {xc}", "data": points}],
            "values": [],
            "rows": points,
            "metadata": {
                "total_valid_points": total_valid,
                "returned_points": len(points),
                "pearson_r": round(float(pear_r), 6) if isinstance(pear_r, int | float) else None,
            },
            "warnings": scatter_warnings,
        }

    # ChartType.HEATMAP
    if configuration.get("mode", "grouped_matrix") == "correlation_matrix":
        corr_method = configuration.get("correlation_method", "pearson")
        corr_res = run_correlation_analysis(
            conn,
            parquet_path,
            descriptors,
            by_name,
            CorrelationAnalysisRequest(
                columns=configuration["columns"],
                method=corr_method,
                filters=merged_filters,
            ),
            settings,
        )
        matrix = (
            corr_res["pearson_matrix"] if corr_method == "pearson" else corr_res["spearman_matrix"]
        )
        cols_list = corr_res["columns"]
        cells = []
        for a in cols_list:
            for b in cols_list:
                cells.append({"row": a, "column": b, "value": matrix.get(a, {}).get(b)})
        return {
            "data_schema": {
                "mode": "correlation_matrix",
                "method": corr_method,
                "columns": cols_list,
            },
            "labels": cols_list,
            "series": [{"name": corr_method, "data": matrix}],
            "rows": cells,
            "metadata": {"constant_columns": corr_res["constant_columns"]},
            "warnings": [*extra_warnings, *corr_res["warnings"]],
        }

    row_col = configuration["row_column"]
    col_col = configuration["column_column"]
    measure = AggregationMetricSpec.model_validate(configuration["measure"])
    agg = run_grouped_aggregation(
        conn,
        parquet_path,
        by_name,
        GroupedAggregationRequest(
            group_by=[row_col, col_col],
            metrics=[measure],
            filters=merged_filters,
            limit=int(configuration.get("limit", 100)),
        ),
        settings,
    )
    row_labels = list(dict.fromkeys(str(r[row_col]) for r in agg["rows"]))
    col_labels = list(dict.fromkeys(str(r[col_col]) for r in agg["rows"]))
    return {
        "data_schema": {
            "mode": "grouped_matrix",
            "row_column": row_col,
            "column_column": col_col,
            "measure": agg["metrics"][0],
        },
        "labels": row_labels,
        "series": [{"name": col_col, "columns": col_labels}],
        "rows": agg["rows"],
        "metadata": {"matched_rows": agg["matched_rows"], "total_cells": agg["total_groups"]},
        "warnings": [*extra_warnings, *agg["warnings"]],
    }
