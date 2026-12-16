"""Schema-aware dashboard builder metadata, field classification & widget schema catalog."""

from __future__ import annotations

import copy
import hashlib
import json
import threading
import uuid
from collections import OrderedDict
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import NotFoundError
from app.models.enums import ChartType, DatasetStatus, ProjectRole, WidgetType
from app.repositories.dataset_repository import DatasetRepository
from app.repositories.profiling_repository import ProfilingRepository
from app.schemas.analytics import AggregationFunction, FilterOperator
from app.schemas.dashboard import (
    BarChartConfig,
    HeatmapChartConfig,
    HistogramChartConfig,
    KPIWidgetConfig,
    LineAreaChartConfig,
    PieDonutChartConfig,
    QualityWidgetConfig,
    ScatterChartConfig,
    TableWidgetConfig,
    TextInsightWidgetConfig,
)
from app.schemas.dashboard_customization import DashboardBreakpointsConfig
from app.services.analytics_source import inspect_parquet_descriptors, resolve_analytical_source
from app.services.dashboard_layout_service import _SIZE_BOUNDS
from app.services.dashboard_theme_service import list_theme_presets
from app.services.permission_service import ActorIdentity, ProjectPermission
from app.services.relationship_service import classify_columns
from app.services.scoping_service import resolve_project_access
from app.services.widget_validation_service import supported_filter_operators_for_descriptor
from app.storage.base import StorageBackend
from app.utils.duckdb_helpers import duckdb_connection, materialized_storage_file

_MAX_META_CACHE = 128
_META_CACHE_LOCK = threading.Lock()
_FIELD_METADATA_CACHE: OrderedDict[str, dict[str, Any]] = OrderedDict()


def clear_builder_metadata_cache() -> None:
    """Clear process-local builder field metadata cache (used in tests)."""
    with _META_CACHE_LOCK:
        _FIELD_METADATA_CACHE.clear()


_WIDGET_TYPE_SPECS: list[dict[str, Any]] = [
    {
        "key": "kpi",
        "widget_type": WidgetType.KPI,
        "chart_type": None,
        "display_name": "KPI / Metric Card",
        "description": (
            "Single aggregate scalar metric with optional fixed target or period comparison."
        ),
        "schema_model": KPIWidgetConfig,
        "supported_display_options": [
            "subtitle",
            "number_format",
            "date_format",
            "null_display",
            "empty_state",
            "tooltip",
            "accent_color",
            "responsive",
        ],
        "required_field_roles": {"metric.column": "numeric_or_count"},
        "default_configuration": {
            "schema_version": 2,
            "metric": {"function": "COUNT", "alias": "total_rows"},
            "number_format": "number",
        },
    },
    {
        "key": "table",
        "widget_type": WidgetType.TABLE,
        "chart_type": None,
        "display_name": "Data Table",
        "description": "Paginated, sortable multi-column table with custom per-column formatting.",
        "schema_model": TableWidgetConfig,
        "supported_display_options": [
            "subtitle",
            "number_format",
            "date_format",
            "null_display",
            "empty_state",
            "responsive",
            "interactions",
        ],
        "required_field_roles": {"columns": "any_columns"},
        "default_configuration": {"schema_version": 2, "columns": [], "page_size": 20},
    },
    {
        "key": "bar",
        "widget_type": WidgetType.CHART,
        "chart_type": ChartType.BAR,
        "display_name": "Bar Chart",
        "description": "Vertical, horizontal, grouped, or stacked categorical bar visualization.",
        "schema_model": BarChartConfig,
        "supported_display_options": [
            "subtitle",
            "number_format",
            "null_display",
            "empty_state",
            "legend",
            "tooltip",
            "x_axis",
            "y_axis",
            "color_palette",
            "responsive",
            "interactions",
        ],
        "required_field_roles": {
            "dimension_column": "categorical_or_boolean",
            "measures": "numeric_or_count",
        },
        "default_configuration": {
            "schema_version": 2,
            "variant": "vertical",
            "measures": [{"function": "COUNT", "alias": "row_count"}],
            "limit": 15,
        },
    },
    {
        "key": "line",
        "widget_type": WidgetType.CHART,
        "chart_type": ChartType.LINE,
        "display_name": "Line Chart",
        "description": "Temporal time-series trend or ordered category progression line chart.",
        "schema_model": LineAreaChartConfig,
        "supported_display_options": [
            "subtitle",
            "number_format",
            "date_format",
            "null_display",
            "empty_state",
            "legend",
            "tooltip",
            "x_axis",
            "y_axis",
            "color_palette",
            "responsive",
            "interactions",
        ],
        "required_field_roles": {
            "date_column": "temporal_for_time_series",
            "measures": "numeric_or_count",
        },
        "default_configuration": {
            "schema_version": 2,
            "mode": "time_series",
            "granularity": "month",
            "missing_periods": "omit",
            "measures": [{"function": "COUNT", "alias": "row_count"}],
        },
    },
    {
        "key": "area",
        "widget_type": WidgetType.CHART,
        "chart_type": ChartType.AREA,
        "display_name": "Area Chart",
        "description": "Filled temporal or ordered-category trend visualization.",
        "schema_model": LineAreaChartConfig,
        "supported_display_options": [
            "subtitle",
            "number_format",
            "date_format",
            "null_display",
            "empty_state",
            "legend",
            "tooltip",
            "x_axis",
            "y_axis",
            "color_palette",
            "responsive",
            "interactions",
        ],
        "required_field_roles": {
            "date_column": "temporal_for_time_series",
            "measures": "numeric_or_count",
        },
        "default_configuration": {
            "schema_version": 2,
            "mode": "time_series",
            "granularity": "month",
            "missing_periods": "omit",
            "measures": [{"function": "COUNT", "alias": "row_count"}],
        },
    },
    {
        "key": "pie",
        "widget_type": WidgetType.CHART,
        "chart_type": ChartType.PIE,
        "display_name": "Pie Chart",
        "description": "Low-cardinality proportional share breakdown with bounded slices.",
        "schema_model": PieDonutChartConfig,
        "supported_display_options": [
            "subtitle",
            "number_format",
            "null_display",
            "empty_state",
            "legend",
            "tooltip",
            "color_palette",
            "responsive",
            "interactions",
        ],
        "required_field_roles": {
            "dimension_column": "low_cardinality_categorical",
            "measure": "numeric_or_count",
        },
        "default_configuration": {
            "schema_version": 2,
            "max_slices": 8,
            "group_other_slices": True,
        },
    },
    {
        "key": "donut",
        "widget_type": WidgetType.CHART,
        "chart_type": ChartType.DONUT,
        "display_name": "Donut Chart",
        "description": "Ring breakdown visualization for compact categorical shares.",
        "schema_model": PieDonutChartConfig,
        "supported_display_options": [
            "subtitle",
            "number_format",
            "null_display",
            "empty_state",
            "legend",
            "tooltip",
            "color_palette",
            "responsive",
            "interactions",
        ],
        "required_field_roles": {
            "dimension_column": "low_cardinality_categorical",
            "measure": "numeric_or_count",
        },
        "default_configuration": {
            "schema_version": 2,
            "max_slices": 8,
            "group_other_slices": True,
            "inner_radius_ratio": 0.55,
        },
    },
    {
        "key": "histogram",
        "widget_type": WidgetType.CHART,
        "chart_type": ChartType.HISTOGRAM,
        "display_name": "Histogram",
        "description": "Equal-width numeric value distribution binned across 2–50 buckets.",
        "schema_model": HistogramChartConfig,
        "supported_display_options": [
            "subtitle",
            "number_format",
            "empty_state",
            "tooltip",
            "x_axis",
            "y_axis",
            "color_palette",
            "responsive",
        ],
        "required_field_roles": {"column": "numeric_non_identifier"},
        "default_configuration": {"schema_version": 2, "bins": 10, "density_mode": "count"},
    },
    {
        "key": "scatter",
        "widget_type": WidgetType.CHART,
        "chart_type": ChartType.SCATTER,
        "display_name": "Scatter Plot",
        "description": (
            "Bounded two-axis correlation plot between non-identifier numeric measures."
        ),
        "schema_model": ScatterChartConfig,
        "supported_display_options": [
            "subtitle",
            "number_format",
            "empty_state",
            "legend",
            "tooltip",
            "x_axis",
            "y_axis",
            "color_palette",
            "responsive",
        ],
        "required_field_roles": {
            "x_column": "numeric_non_identifier",
            "y_column": "numeric_non_identifier",
        },
        "default_configuration": {"schema_version": 2, "limit": 250, "point_radius": 4},
    },
    {
        "key": "heatmap",
        "widget_type": WidgetType.CHART,
        "chart_type": ChartType.HEATMAP,
        "display_name": "Heatmap",
        "description": "Numeric correlation matrix or 2-dimension grouped intensity matrix.",
        "schema_model": HeatmapChartConfig,
        "supported_display_options": [
            "subtitle",
            "number_format",
            "empty_state",
            "legend",
            "tooltip",
            "x_axis",
            "y_axis",
            "color_palette",
            "responsive",
            "interactions",
        ],
        "required_field_roles": {"columns_or_dimensions": "numeric_correlation_or_2d_grouped"},
        "default_configuration": {"schema_version": 2, "mode": "grouped_matrix", "limit": 100},
    },
    {
        "key": "quality",
        "widget_type": WidgetType.QUALITY,
        "chart_type": None,
        "display_name": "Data Quality Summary",
        "description": "Displays Phase 4 DatasetProfile validation metrics and issue breakdowns.",
        "schema_model": QualityWidgetConfig,
        "supported_display_options": [
            "subtitle",
            "empty_state",
            "legend",
            "tooltip",
            "color_palette",
            "responsive",
        ],
        "required_field_roles": {"dataset_version_id": "profiled_version_recommended"},
        "default_configuration": {"schema_version": 2, "max_issues": 10, "min_severity": "INFO"},
    },
    {
        "key": "text",
        "widget_type": WidgetType.TEXT,
        "chart_type": None,
        "display_name": "Text / Insight Card",
        "description": (
            "Curated narrative text paired with optional deterministic Phase 5 summary metrics."
        ),
        "schema_model": TextInsightWidgetConfig,
        "supported_display_options": [
            "subtitle",
            "number_format",
            "empty_state",
            "accent_color",
            "responsive",
        ],
        "required_field_roles": {},
        "default_configuration": {
            "schema_version": 2,
            "content": "Summary observations",
            "content_format": "plain_text",
        },
    },
]

_WIDGET_SPEC_BY_KEY = {item["key"]: item for item in _WIDGET_TYPE_SPECS}


class DashboardBuilderService:
    """Provides schema-aware configuration discovery without leaking internal paths or secrets."""

    @staticmethod
    def get_widget_type_catalog(*, include_schemas: bool = False) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for spec in _WIDGET_TYPE_SPECS:
            min_w, max_w, min_h, max_h = _SIZE_BOUNDS[spec["widget_type"]]
            entry = {
                "key": spec["key"],
                "widget_type": spec["widget_type"],
                "chart_type": spec["chart_type"],
                "display_name": spec["display_name"],
                "description": spec["description"],
                "size_bounds": {
                    "min_width": min_w,
                    "max_width": max_w,
                    "min_height": min_h,
                    "max_height": max_h,
                },
                "supported_display_options": spec["supported_display_options"],
                "required_field_roles": spec["required_field_roles"],
                "default_configuration": spec["default_configuration"],
                "default_display_options": {"schema_version": 2, "null_display": "dash"},
                "configuration_json_schema": (
                    spec["schema_model"].model_json_schema() if include_schemas else None
                ),
            }
            out.append(entry)
        return out

    @staticmethod
    def get_widget_type_schema(widget_key: str) -> dict[str, Any]:
        spec = _WIDGET_SPEC_BY_KEY.get(widget_key.strip().lower())
        if spec is None:
            raise NotFoundError(
                f"Unknown widget or chart type '{widget_key}'.",
                details={
                    "code": "UNKNOWN_WIDGET_TYPE",
                    "supported_keys": list(_WIDGET_SPEC_BY_KEY.keys()),
                },
            )
        min_w, max_w, min_h, max_h = _SIZE_BOUNDS[spec["widget_type"]]
        return {
            "key": spec["key"],
            "widget_type": spec["widget_type"],
            "chart_type": spec["chart_type"],
            "display_name": spec["display_name"],
            "description": spec["description"],
            "size_bounds": {
                "min_width": min_w,
                "max_width": max_w,
                "min_height": min_h,
                "max_height": max_h,
            },
            "supported_display_options": spec["supported_display_options"],
            "required_field_roles": spec["required_field_roles"],
            "default_configuration": spec["default_configuration"],
            "default_display_options": {"schema_version": 2, "null_display": "dash"},
            "configuration_json_schema": spec["schema_model"].model_json_schema(),
        }

    @staticmethod
    def list_builder_datasets(
        db: Session,
        actor: ActorIdentity,
        *,
        project_id: uuid.UUID,
        search: str | None = None,
        include_archived: bool = False,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        ctx = resolve_project_access(
            db,
            actor,
            project_id,
            permission=ProjectPermission.INSPECT_DATA,
        )
        status_filter = None if include_archived else DatasetStatus.ACTIVE
        datasets, total = DatasetRepository.list_datasets_in_project(
            db,
            workspace_id=ctx.workspace.id,
            project_id=ctx.project.id,
            status=status_filter,
            search=search,
            sort_by="updated_at",
            sort_order="desc",
            limit=limit,
            offset=offset,
        )
        ds_ids = [d.id for d in datasets]
        versions = DatasetRepository.list_completed_versions_for_datasets(
            db,
            workspace_id=ctx.workspace.id,
            project_id=ctx.project.id,
            dataset_ids=ds_ids,
        )
        runs = ProfilingRepository.list_completed_runs_for_datasets(
            db,
            workspace_id=ctx.workspace.id,
            project_id=ctx.project.id,
            dataset_ids=ds_ids,
        )

        vers_by_ds: dict[uuid.UUID, list[dict[str, Any]]] = {}
        for v in versions:
            vers_by_ds.setdefault(v.dataset_id, []).append(
                {
                    "id": v.id,
                    "version_number": v.version_number,
                    "original_filename": v.original_filename,
                    "row_count": v.row_count,
                    "column_count": v.column_count,
                    "created_at": v.created_at,
                }
            )

        runs_by_ds: dict[uuid.UUID, list[dict[str, Any]]] = {}
        for r in runs:
            runs_by_ds.setdefault(r.dataset_id, []).append(
                {
                    "id": r.id,
                    "source_version_id": r.source_version_id,
                    "output_row_count": r.output_row_count,
                    "output_column_count": r.output_column_count,
                    "completed_at": r.completed_at,
                }
            )

        items: list[dict[str, Any]] = []
        for ds in datasets:
            ds_vers = vers_by_ds.get(ds.id, [])
            items.append(
                {
                    "dataset_id": ds.id,
                    "name": ds.name,
                    "description": ds.description,
                    "status": ds.status.value,
                    "latest_version_id": ds_vers[0]["id"] if ds_vers else None,
                    "versions": ds_vers[:10],
                    "cleaning_runs": runs_by_ds.get(ds.id, [])[:10],
                }
            )
        return items, total

    @staticmethod
    def get_dataset_fields(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        *,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID,
        cleaning_run_id: uuid.UUID | None = None,
    ) -> dict[str, Any]:
        # Always authenticate & authorize BEFORE reading any metadata cache!
        source = resolve_analytical_source(
            db,
            actor,
            storage,
            dataset_id=dataset_id,
            version_id=version_id,
            cleaning_run_id=cleaning_run_id,
            permission=ProjectPermission.INSPECT_DATA,
        )
        profile = (
            ProfilingRepository.get_profile_by_version(
                db,
                workspace_id=source.workspace_id,
                project_id=source.project_id,
                dataset_id=source.dataset.id,
                version_id=source.version.id,
            )
            if source.cleaning_run is None
            else None
        )

        cache_sig = hashlib.sha256(
            json.dumps(
                {
                    "workspace_id": str(source.workspace_id),
                    "project_id": str(source.project_id),
                    "dataset_id": str(source.dataset.id),
                    "version_id": str(source.version.id),
                    "cleaning_run_id": str(source.cleaning_run.id) if source.cleaning_run else None,
                    "checksum": source.source_checksum_sha256,
                    "profile_id": str(profile.id) if profile else None,
                },
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()

        with _META_CACHE_LOCK:
            cached = _FIELD_METADATA_CACHE.get(cache_sig)
            if cached is not None:
                _FIELD_METADATA_CACHE.move_to_end(cache_sig)
                return copy.deepcopy(cached)

        with (
            materialized_storage_file(storage, source.storage_key, settings.CSV_TEMP_DIR) as pq,
            duckdb_connection(settings.CSV_TEMP_DIR) as conn,
        ):
            descriptors, by_name = inspect_parquet_descriptors(conn, pq, source.schema_columns_raw)
            total_rows, classified, grouped, warnings = classify_columns(
                conn, pq, descriptors, profile, settings
            )

        fields_out: list[dict[str, Any]] = []
        for entry in classified:
            col_name = str(entry["column_name"])
            desc = by_name[col_name]
            role = str(entry["analytical_role"])

            eligible_roles: list[str] = ["table_column"]
            if entry["non_null_count"] > 0:
                eligible_roles.append("filter")
            if desc.is_numeric and not desc.is_identifier_like and role == "numeric_measure":
                eligible_roles.append("measure")
            if desc.is_temporal:
                eligible_roles.append("temporal")
            if desc.is_boolean:
                eligible_roles.append("boolean")
            if role in ("categorical", "boolean") or (
                not desc.is_numeric and not desc.is_temporal and role != "empty"
            ):
                eligible_roles.append("dimension")

            if desc.is_numeric and not desc.is_identifier_like:
                supported_aggs = list(AggregationFunction)
            elif desc.is_temporal or desc.is_text:
                supported_aggs = [
                    AggregationFunction.COUNT,
                    AggregationFunction.COUNT_DISTINCT,
                    AggregationFunction.MIN,
                    AggregationFunction.MAX,
                ]
            else:
                supported_aggs = [
                    AggregationFunction.COUNT,
                    AggregationFunction.COUNT_DISTINCT,
                ]

            fields_out.append(
                {
                    **entry,
                    "eligible_roles": eligible_roles,
                    "supported_aggregations": [a.value for a in supported_aggs],
                    "supported_filter_operators": [
                        op.value for op in supported_filter_operators_for_descriptor(desc)
                    ],
                }
            )

        result = {
            "project_id": source.project_id,
            "dataset_id": source.dataset.id,
            "dataset_version_id": source.version.id,
            "cleaning_run_id": source.cleaning_run.id if source.cleaning_run else None,
            "source_kind": source.source_kind,
            "source_checksum_sha256": source.source_checksum_sha256,
            "total_rows": total_rows,
            "fields": fields_out,
            "eligible_measures": [c["column_name"] for c in grouped["numeric_measures"]],
            "eligible_dimensions": [
                c["column_name"]
                for c in (grouped["categorical_dimensions"] + grouped["boolean_columns"])
            ],
            "eligible_temporal_fields": [c["column_name"] for c in grouped["temporal_dimensions"]],
            "identifier_columns": [c["column_name"] for c in grouped["identifier_columns"]],
            "warnings": warnings,
        }

        with _META_CACHE_LOCK:
            _FIELD_METADATA_CACHE[cache_sig] = copy.deepcopy(result)
            _FIELD_METADATA_CACHE.move_to_end(cache_sig)
            while len(_FIELD_METADATA_CACHE) > _MAX_META_CACHE:
                _FIELD_METADATA_CACHE.popitem(last=False)

        return result

    @staticmethod
    def get_project_builder_metadata(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        *,
        project_id: uuid.UUID,
    ) -> dict[str, Any]:
        ctx = resolve_project_access(
            db,
            actor,
            project_id,
            permission=ProjectPermission.INSPECT_DATA,
        )
        eff_role = ctx.effective_project_role
        datasets_list, total_ds = DashboardBuilderService.list_builder_datasets(
            db,
            actor,
            project_id=project_id,
            limit=25,
            offset=0,
        )
        return {
            "project_id": ctx.project.id,
            "workspace_id": ctx.workspace.id,
            "actor_role": eff_role.value if eff_role else None,
            "capabilities": {
                "can_customize_drafts": eff_role in (ProjectRole.ADMIN, ProjectRole.EDITOR),
                "can_publish": eff_role == ProjectRole.ADMIN,
                "can_inspect_datasets": True,
            },
            "config_schema_version": settings.DASHBOARD_CONFIG_SCHEMA_VERSION,
            "limits": {
                "grid_columns": settings.DASHBOARD_GRID_COLUMNS,
                "max_widgets": settings.DASHBOARD_MAX_WIDGETS,
                "max_table_rows": settings.DASHBOARD_MAX_TABLE_ROWS,
                "max_runtime_filters": settings.DASHBOARD_MAX_RUNTIME_FILTERS,
                "max_scatter_points": settings.DASHBOARD_MAX_SCATTER_POINTS,
                "max_interactions": settings.DASHBOARD_MAX_INTERACTIONS,
                "max_interaction_targets": settings.DASHBOARD_MAX_INTERACTION_TARGETS,
                "max_interaction_depth": settings.DASHBOARD_MAX_INTERACTION_DEPTH,
                "max_widget_columns": settings.DASHBOARD_MAX_WIDGET_COLUMNS,
                "max_config_bytes": settings.DASHBOARD_MAX_CONFIG_BYTES,
                "max_config_depth": settings.DASHBOARD_MAX_CONFIG_DEPTH,
            },
            "default_breakpoints": DashboardBreakpointsConfig().model_dump(mode="json"),
            "widget_types": DashboardBuilderService.get_widget_type_catalog(include_schemas=False),
            "theme_presets": [
                {
                    "id": p["id"],
                    "name": p["name"],
                    "description": p["description"],
                    "modes_supported": p["modes_supported"],
                }
                for p in list_theme_presets()
            ],
            "aggregation_functions": [a.value for a in AggregationFunction],
            "filter_operators_by_type": {
                "number": [
                    FilterOperator.EQUALS.value,
                    FilterOperator.NOT_EQUALS.value,
                    FilterOperator.GREATER_THAN.value,
                    FilterOperator.GREATER_THAN_OR_EQUAL.value,
                    FilterOperator.LESS_THAN.value,
                    FilterOperator.LESS_THAN_OR_EQUAL.value,
                    FilterOperator.BETWEEN.value,
                    FilterOperator.IN.value,
                    FilterOperator.NOT_IN.value,
                    FilterOperator.IS_NULL.value,
                    FilterOperator.IS_NOT_NULL.value,
                ],
                "date": [
                    FilterOperator.EQUALS.value,
                    FilterOperator.NOT_EQUALS.value,
                    FilterOperator.GREATER_THAN.value,
                    FilterOperator.GREATER_THAN_OR_EQUAL.value,
                    FilterOperator.LESS_THAN.value,
                    FilterOperator.LESS_THAN_OR_EQUAL.value,
                    FilterOperator.BETWEEN.value,
                    FilterOperator.IN.value,
                    FilterOperator.NOT_IN.value,
                    FilterOperator.IS_NULL.value,
                    FilterOperator.IS_NOT_NULL.value,
                ],
                "boolean": [
                    FilterOperator.EQUALS.value,
                    FilterOperator.NOT_EQUALS.value,
                    FilterOperator.IS_NULL.value,
                    FilterOperator.IS_NOT_NULL.value,
                ],
                "text": [
                    FilterOperator.EQUALS.value,
                    FilterOperator.NOT_EQUALS.value,
                    FilterOperator.CONTAINS.value,
                    FilterOperator.STARTS_WITH.value,
                    FilterOperator.ENDS_WITH.value,
                    FilterOperator.IN.value,
                    FilterOperator.NOT_IN.value,
                    FilterOperator.IS_NULL.value,
                    FilterOperator.IS_NOT_NULL.value,
                ],
            },
            "datasets": datasets_list,
            "total_datasets": total_ds,
        }
