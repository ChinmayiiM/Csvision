"""Strict schema, column-type, presentation, filter, and tenant source validation for widgets."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError as PydanticValidationError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.models.enums import ChartType, DatasetStatus, WidgetType
from app.repositories.dataset_repository import DatasetRepository
from app.schemas.analytics import (
    AggregationFunction,
    AggregationMetricSpec,
    FilterGroup,
    FilterOperator,
    FilterRule,
)
from app.schemas.dashboard import (
    BarChartConfig,
    DashboardFilterSpec,
    HeatmapChartConfig,
    HistogramChartConfig,
    KPIWidgetConfig,
    LineAreaChartConfig,
    PieDonutChartConfig,
    QualityWidgetConfig,
    ScatterChartConfig,
    TableWidgetConfig,
    TextInsightWidgetConfig,
    WidgetSourceSpec,
)
from app.schemas.dashboard_customization import (
    WidgetDisplayOptionsConfig,
    assert_config_bounds,
)
from app.services.analytics_source import (
    ColumnDescriptor,
    ResolvedAnalyticalSource,
    inspect_parquet_descriptors,
    resolve_analytical_source,
)
from app.services.filter_service import compile_filter_group
from app.services.permission_service import ActorIdentity, ProjectPermission
from app.storage.base import StorageBackend
from app.utils.duckdb_helpers import (
    duckdb_connection,
    materialized_storage_file,
    validate_columns_exist,
)

_NUMERIC_AGG_FUNCTIONS = frozenset(
    {
        AggregationFunction.SUM,
        AggregationFunction.AVG,
        AggregationFunction.MEDIAN,
        AggregationFunction.STDDEV,
        AggregationFunction.VARIANCE,
    }
)

_FILTER_OPS_BY_FAMILY: dict[str, frozenset[FilterOperator]] = {
    "number": frozenset(
        {
            FilterOperator.EQUALS,
            FilterOperator.NOT_EQUALS,
            FilterOperator.GREATER_THAN,
            FilterOperator.GREATER_THAN_OR_EQUAL,
            FilterOperator.LESS_THAN,
            FilterOperator.LESS_THAN_OR_EQUAL,
            FilterOperator.BETWEEN,
            FilterOperator.IN,
            FilterOperator.NOT_IN,
            FilterOperator.IS_NULL,
            FilterOperator.IS_NOT_NULL,
        }
    ),
    "date": frozenset(
        {
            FilterOperator.EQUALS,
            FilterOperator.NOT_EQUALS,
            FilterOperator.GREATER_THAN,
            FilterOperator.GREATER_THAN_OR_EQUAL,
            FilterOperator.LESS_THAN,
            FilterOperator.LESS_THAN_OR_EQUAL,
            FilterOperator.BETWEEN,
            FilterOperator.IN,
            FilterOperator.NOT_IN,
            FilterOperator.IS_NULL,
            FilterOperator.IS_NOT_NULL,
        }
    ),
    "boolean": frozenset(
        {
            FilterOperator.EQUALS,
            FilterOperator.NOT_EQUALS,
            FilterOperator.IS_NULL,
            FilterOperator.IS_NOT_NULL,
        }
    ),
    "text": frozenset(
        {
            FilterOperator.EQUALS,
            FilterOperator.NOT_EQUALS,
            FilterOperator.CONTAINS,
            FilterOperator.STARTS_WITH,
            FilterOperator.ENDS_WITH,
            FilterOperator.IN,
            FilterOperator.NOT_IN,
            FilterOperator.IS_NULL,
            FilterOperator.IS_NOT_NULL,
        }
    ),
}


def descriptor_filter_family(desc: ColumnDescriptor) -> str:
    """Return canonical filter family ('number', 'date', 'boolean', 'text') for a column."""
    if desc.is_boolean:
        return "boolean"
    if desc.is_temporal:
        return "date"
    if desc.is_numeric:
        return "number"
    return "text"


def supported_filter_operators_for_descriptor(desc: ColumnDescriptor) -> list[FilterOperator]:
    """Return deterministically ordered allowed FilterOperators for a column descriptor."""
    allowed = _FILTER_OPS_BY_FAMILY[descriptor_filter_family(desc)]
    return [op for op in FilterOperator if op in allowed]


@dataclass(slots=True)
class ValidatedWidgetPayload:
    """Normalized widget configuration, display options, and immutable source metadata."""

    widget_type: WidgetType
    chart_type: ChartType | None
    configuration: dict[str, Any]
    data_source_config: dict[str, Any]
    source: ResolvedAnalyticalSource | None
    expected_source_checksum: str | None
    display_options: dict[str, Any] = field(default_factory=dict)


def _validate_metric_against_schema(
    metric: AggregationMetricSpec,
    by_name: dict[str, ColumnDescriptor],
    *,
    label: str = "metric",
) -> None:
    if metric.function == AggregationFunction.COUNT:
        if metric.column is not None:
            validate_columns_exist([metric.column], by_name.keys())
        return
    assert metric.column is not None
    validate_columns_exist([metric.column], by_name.keys())
    desc = by_name[metric.column]
    if metric.function in _NUMERIC_AGG_FUNCTIONS:
        if not desc.is_numeric:
            raise ValidationError(
                f"Widget {label} '{metric.function.value}' requires a numeric column; "
                f"'{desc.name}' is '{desc.inferred_type}'.",
                details={"code": "INCOMPATIBLE_WIDGET_COLUMN", "column": desc.name},
            )
        if desc.is_identifier_like:
            raise ValidationError(
                f"Widget {label} '{metric.function.value}' cannot be applied to identifier-like "
                f"column '{desc.name}'.",
                details={"code": "IDENTIFIER_COLUMN_EXCLUDED", "column": desc.name},
            )


def _require_non_id_numeric(col_name: str, by_name: dict[str, ColumnDescriptor], role: str) -> None:
    validate_columns_exist([col_name], by_name.keys())
    desc = by_name[col_name]
    if not desc.is_numeric:
        raise ValidationError(
            f"Widget {role} '{col_name}' must be numeric (got '{desc.inferred_type}').",
            details={"code": "INCOMPATIBLE_WIDGET_COLUMN", "column": col_name},
        )
    if desc.is_identifier_like:
        raise ValidationError(
            f"Widget {role} '{col_name}' cannot reference an identifier-like column.",
            details={"code": "IDENTIFIER_COLUMN_EXCLUDED", "column": col_name},
        )


def _parse_pydantic_config(
    model_cls: type[Any],
    raw: dict[str, Any],
    *,
    error_code: str = "INVALID_WIDGET_CONFIGURATION",
) -> Any:
    try:
        return model_cls.model_validate(raw)
    except PydanticValidationError as exc:
        raise ValidationError(
            f"Invalid configuration for {model_cls.__name__}: {exc.errors()[0]['msg']}",
            details={"code": error_code, "errors": exc.errors()},
        ) from exc


def validate_widget_display_options(
    *,
    widget_type: WidgetType,
    chart_type: ChartType | None,
    normalized_cfg: dict[str, Any],
    raw_display_options: dict[str, Any] | None,
    settings: Settings,
) -> dict[str, Any]:
    """Validate bounded display_options and reject unsupported per-widget combinations."""
    payload = raw_display_options if raw_display_options is not None else {}
    assert_config_bounds(
        payload,
        max_depth=settings.DASHBOARD_MAX_CONFIG_DEPTH,
        max_bytes=settings.DASHBOARD_MAX_CONFIG_BYTES,
        error_code="INVALID_WIDGET_CONFIGURATION",
        context="Widget display_options",
    )
    opts = _parse_pydantic_config(
        WidgetDisplayOptionsConfig,
        payload,
        error_code="INVALID_WIDGET_CONFIGURATION",
    )

    if opts.null_display == "custom" and not opts.null_label:
        raise ValidationError(
            "Widget display_options with null_display='custom' requires 'null_label'.",
            details={"code": "INVALID_WIDGET_CONFIGURATION", "field": "null_label"},
        )

    # Compatibility matrix per widget/chart type
    if widget_type in (WidgetType.KPI, WidgetType.TABLE, WidgetType.QUALITY, WidgetType.TEXT):
        if opts.x_axis is not None or opts.y_axis is not None:
            raise ValidationError(
                f"Widget type '{widget_type.value}' does not support 'x_axis' or 'y_axis'.",
                details={"code": "INVALID_WIDGET_CONFIGURATION"},
            )
    if (
        widget_type in (WidgetType.KPI, WidgetType.TABLE, WidgetType.TEXT)
        and opts.legend is not None
    ):
        raise ValidationError(
            f"Widget type '{widget_type.value}' does not support 'legend'.",
            details={"code": "INVALID_WIDGET_CONFIGURATION"},
        )
    if widget_type == WidgetType.TEXT and opts.number_format is not None:
        if not normalized_cfg.get("summary_bindings"):
            raise ValidationError(
                "Text widget 'number_format' requires at least one numeric summary_binding.",
                details={"code": "INVALID_WIDGET_CONFIGURATION"},
            )
    if widget_type == WidgetType.KPI and opts.date_format is not None:
        comp = normalized_cfg.get("comparison") or {}
        if comp.get("mode") != "previous_period":
            raise ValidationError(
                "KPI widget 'date_format' is only supported when comparison mode is "
                "'previous_period'.",
                details={"code": "INVALID_WIDGET_CONFIGURATION"},
            )
    if widget_type == WidgetType.CHART:
        if chart_type in (ChartType.PIE, ChartType.DONUT):
            if opts.x_axis is not None or opts.y_axis is not None:
                raise ValidationError(
                    f"Chart type '{chart_type.value}' does not support axis configurations.",
                    details={"code": "INVALID_WIDGET_CONFIGURATION"},
                )
            if opts.date_format is not None:
                raise ValidationError(
                    f"Chart type '{chart_type.value}' does not support 'date_format'.",
                    details={"code": "INVALID_WIDGET_CONFIGURATION"},
                )
        elif (
            chart_type in (ChartType.HISTOGRAM, ChartType.SCATTER) and opts.date_format is not None
        ):
            raise ValidationError(
                f"Chart type '{chart_type.value}' does not support 'date_format'.",
                details={"code": "INVALID_WIDGET_CONFIGURATION"},
            )
        elif chart_type in (ChartType.LINE, ChartType.AREA):
            if opts.date_format is not None and normalized_cfg.get("mode") != "time_series":
                raise ValidationError(
                    f"{chart_type.value.title()} chart 'date_format' requires mode='time_series'.",
                    details={"code": "INVALID_WIDGET_CONFIGURATION"},
                )

    return opts.model_dump(mode="json", exclude_none=True)


def validate_widget_definition(
    db: Session,
    actor: ActorIdentity,
    settings: Settings,
    storage: StorageBackend,
    *,
    project_id: uuid.UUID,
    workspace_id: uuid.UUID,
    widget_type: WidgetType,
    chart_type: ChartType | None,
    data_source: WidgetSourceSpec,
    configuration: dict[str, Any],
    display_options: dict[str, Any] | None = None,
    allow_archived_dataset: bool = False,
) -> ValidatedWidgetPayload:
    """Validate widget/chart pairing, dataset lineage, column compatibility, and presentation."""
    assert_config_bounds(
        configuration,
        max_depth=settings.DASHBOARD_MAX_CONFIG_DEPTH,
        max_bytes=settings.DASHBOARD_MAX_CONFIG_BYTES,
        error_code="INVALID_WIDGET_CONFIGURATION",
        context="Widget configuration",
    )

    if widget_type == WidgetType.CHART:
        if chart_type is None:
            raise ValidationError(
                "chart_type is required when widget_type is 'chart'.",
                details={"code": "MISSING_CHART_TYPE"},
            )
    elif chart_type is not None:
        raise ValidationError(
            f"chart_type must be omitted for widget_type '{widget_type.value}'.",
            details={"code": "UNEXPECTED_CHART_TYPE"},
        )

    source: ResolvedAnalyticalSource | None = None
    descriptors_by_name: dict[str, ColumnDescriptor] = {}
    if data_source.dataset_id is not None:
        assert data_source.dataset_version_id is not None
        source = resolve_analytical_source(
            db,
            actor,
            storage,
            dataset_id=data_source.dataset_id,
            version_id=data_source.dataset_version_id,
            cleaning_run_id=data_source.cleaning_run_id,
            permission=ProjectPermission.INSPECT_DATA,
        )
        if source.project_id != project_id or source.workspace_id != workspace_id:
            raise ForbiddenError(
                "Widget source dataset does not belong to the dashboard's project.",
                details={"code": "CROSS_PROJECT_SOURCE_FORBIDDEN"},
            )
        if not allow_archived_dataset and source.dataset.status == DatasetStatus.ARCHIVED:
            raise ConflictError(
                "Cannot bind a new or updated dashboard widget to an archived dataset.",
                details={"code": "ARCHIVED_DATASET_SOURCE"},
            )

        with (
            materialized_storage_file(storage, source.storage_key, settings.CSV_TEMP_DIR) as pq,
            duckdb_connection(settings.CSV_TEMP_DIR) as conn,
        ):
            _descs, descriptors_by_name = inspect_parquet_descriptors(
                conn, pq, source.schema_columns_raw
            )

        if data_source.allowed_filter_columns:
            validate_columns_exist(data_source.allowed_filter_columns, descriptors_by_name.keys())
    elif widget_type != WidgetType.TEXT:
        raise ValidationError(
            f"Widget type '{widget_type.value}' requires an explicit dataset_id and "
            "dataset_version_id.",
            details={"code": "MISSING_WIDGET_DATA_SOURCE"},
        )

    normalized_cfg: dict[str, Any]
    if widget_type == WidgetType.KPI:
        cfg = _parse_pydantic_config(KPIWidgetConfig, configuration)
        _validate_metric_against_schema(cfg.metric, descriptors_by_name, label="KPI metric")
        if cfg.comparison and cfg.comparison.mode == "previous_period":
            if not cfg.comparison.date_column:
                raise ValidationError(
                    "KPI previous_period comparison requires 'date_column'.",
                    details={"code": "INVALID_KPI_COMPARISON"},
                )
            validate_columns_exist([cfg.comparison.date_column], descriptors_by_name.keys())
            if not descriptors_by_name[cfg.comparison.date_column].is_temporal:
                raise ValidationError(
                    f"KPI comparison date_column '{cfg.comparison.date_column}' must be temporal.",
                    details={"code": "INCOMPATIBLE_WIDGET_COLUMN"},
                )
        if len(cfg.conditional_thresholds) > settings.DASHBOARD_MAX_CONDITIONAL_RULES:
            raise ValidationError(
                "KPI conditional_thresholds exceeds maximum rule count.",
                details={"code": "INVALID_WIDGET_CONFIGURATION"},
            )
        compile_filter_group(cfg.filters, descriptors_by_name, settings)
        normalized_cfg = cfg.model_dump(mode="json")

    elif widget_type == WidgetType.TABLE:
        cfg = _parse_pydantic_config(TableWidgetConfig, configuration)
        max_cols = min(settings.DASHBOARD_MAX_WIDGET_COLUMNS, 50)
        if len(cfg.columns) > max_cols:
            raise ValidationError(
                f"Table columns cannot exceed {max_cols}.",
                details={"code": "INVALID_WIDGET_CONFIGURATION"},
            )
        if cfg.page_size > settings.DASHBOARD_MAX_TABLE_ROWS:
            raise ValidationError(
                f"Table page_size cannot exceed {settings.DASHBOARD_MAX_TABLE_ROWS}.",
                details={"code": "TABLE_PAGE_SIZE_EXCEEDED"},
            )
        validate_columns_exist(cfg.columns, descriptors_by_name.keys())
        if cfg.sort_by is not None and cfg.sort_by not in descriptors_by_name:
            raise ValidationError(
                f"Table sort_by column '{cfg.sort_by}' does not exist in dataset.",
                details={"code": "INVALID_SORT_COLUMN"},
            )
        for col_name, col_opt in cfg.column_options.items():
            col_desc = descriptors_by_name[col_name]
            if col_opt.number_format is not None and not col_desc.is_numeric:
                raise ValidationError(
                    f"Table column '{col_name}' cannot specify number_format for type "
                    f"'{col_desc.inferred_type}'.",
                    details={"code": "INVALID_FIELD_BINDING", "column": col_name},
                )
            if col_opt.date_format is not None and not col_desc.is_temporal:
                raise ValidationError(
                    f"Table column '{col_name}' cannot specify date_format for type "
                    f"'{col_desc.inferred_type}'.",
                    details={"code": "INVALID_FIELD_BINDING", "column": col_name},
                )
        if len(cfg.conditional_rules) > settings.DASHBOARD_MAX_CONDITIONAL_RULES:
            raise ValidationError(
                "Table conditional_rules exceeds maximum rule count.",
                details={"code": "INVALID_WIDGET_CONFIGURATION"},
            )
        for rule in cfg.conditional_rules:
            validate_columns_exist([rule.column], descriptors_by_name.keys())
            desc = descriptors_by_name[rule.column]
            allowed_ops = _FILTER_OPS_BY_FAMILY[descriptor_filter_family(desc)]
            if rule.operator not in allowed_ops:
                raise ValidationError(
                    f"Table conditional rule operator '{rule.operator.value}' is incompatible "
                    f"with column '{rule.column}' ({desc.inferred_type}).",
                    details={"code": "INVALID_WIDGET_CONFIGURATION", "column": rule.column},
                )
            compile_filter_group(
                FilterGroup(
                    logic="AND",
                    conditions=[
                        FilterRule(
                            column=rule.column,
                            operator=rule.operator,
                            value=rule.value,
                            values=rule.values,
                        )
                    ],
                ),
                descriptors_by_name,
                settings,
            )
        compile_filter_group(cfg.filters, descriptors_by_name, settings)
        normalized_cfg = cfg.model_dump(mode="json")

    elif widget_type == WidgetType.QUALITY:
        cfg = _parse_pydantic_config(QualityWidgetConfig, configuration)
        normalized_cfg = cfg.model_dump(mode="json")

    elif widget_type == WidgetType.TEXT:
        cfg = _parse_pydantic_config(TextInsightWidgetConfig, configuration)
        if (cfg.summary_bindings or cfg.filters) and source is None:
            raise ValidationError(
                "Text widget with summary_bindings or filters requires a dataset source.",
                details={"code": "MISSING_WIDGET_DATA_SOURCE"},
            )
        for binding in cfg.summary_bindings:
            _validate_metric_against_schema(
                AggregationMetricSpec(column=binding.column, function=binding.function),
                descriptors_by_name,
                label="summary binding",
            )
        if cfg.filters is not None:
            compile_filter_group(cfg.filters, descriptors_by_name, settings)
        normalized_cfg = cfg.model_dump(mode="json")

    else:  # WidgetType.CHART
        normalized_cfg = _validate_chart_configuration(
            chart_type, configuration, descriptors_by_name, settings
        )

    normalized_display = validate_widget_display_options(
        widget_type=widget_type,
        chart_type=chart_type,
        normalized_cfg=normalized_cfg,
        raw_display_options=display_options,
        settings=settings,
    )

    source_cfg = {
        "source_kind": source.source_kind if source else "static",
        "dataset_id": str(source.dataset.id) if source else None,
        "dataset_version_id": str(source.version.id) if source else None,
        "cleaning_run_id": str(source.cleaning_run.id)
        if (source and source.cleaning_run)
        else None,
        "source_checksum_sha256": source.source_checksum_sha256 if source else None,
        "allowed_filter_columns": list(dict.fromkeys(data_source.allowed_filter_columns)),
    }

    return ValidatedWidgetPayload(
        widget_type=widget_type,
        chart_type=chart_type,
        configuration=normalized_cfg,
        data_source_config=source_cfg,
        source=source,
        expected_source_checksum=source.source_checksum_sha256 if source else None,
        display_options=normalized_display,
    )


def _validate_chart_configuration(
    chart_type: ChartType | None,
    configuration: dict[str, Any],
    by_name: dict[str, ColumnDescriptor],
    settings: Settings,
) -> dict[str, Any]:
    if chart_type == ChartType.BAR:
        cfg = _parse_pydantic_config(BarChartConfig, configuration)
        validate_columns_exist([cfg.dimension_column], by_name.keys())
        if cfg.series_column:
            validate_columns_exist([cfg.series_column], by_name.keys())
        measure_aliases: set[str] = set()
        for m in cfg.measures:
            _validate_metric_against_schema(m, by_name, label="bar measure")
            alias = m.alias or f"{m.function.value.lower()}_{m.column or 'rows'}"
            measure_aliases.add(alias)
        if (
            cfg.sort_by
            and cfg.sort_by not in measure_aliases
            and cfg.sort_by != cfg.dimension_column
        ):
            raise ValidationError(
                f"Bar sort_by '{cfg.sort_by}' must match dimension_column or a measure alias.",
                details={"code": "INVALID_SORT_COLUMN"},
            )
        compile_filter_group(cfg.filters, by_name, settings)
        return cfg.model_dump(mode="json")

    if chart_type in (ChartType.LINE, ChartType.AREA):
        cfg = _parse_pydantic_config(LineAreaChartConfig, configuration)
        if cfg.mode == "time_series":
            assert cfg.date_column is not None
            validate_columns_exist([cfg.date_column], by_name.keys())
            if not by_name[cfg.date_column].is_temporal:
                raise ValidationError(
                    f"{chart_type.value.title()} chart time_series date_column "
                    f"'{cfg.date_column}' must be DATE or DATETIME.",
                    details={"code": "INCOMPATIBLE_WIDGET_COLUMN", "column": cfg.date_column},
                )
        else:
            assert cfg.dimension_column is not None
            validate_columns_exist([cfg.dimension_column], by_name.keys())
        if cfg.group_by_column:
            validate_columns_exist([cfg.group_by_column], by_name.keys())
        if (
            cfg.stacked
            and chart_type == ChartType.LINE
            and len(cfg.measures) == 1
            and not cfg.group_by_column
        ):
            raise ValidationError(
                "Stacked line chart requires multiple measures, group_by_column, or area chart.",
                details={"code": "INVALID_WIDGET_CONFIGURATION"},
            )
        for m in cfg.measures:
            _validate_metric_against_schema(m, by_name, label="series measure")
        compile_filter_group(cfg.filters, by_name, settings)
        return cfg.model_dump(mode="json")

    if chart_type in (ChartType.PIE, ChartType.DONUT):
        cfg = _parse_pydantic_config(PieDonutChartConfig, configuration)
        if (
            chart_type == ChartType.PIE
            and cfg.inner_radius_ratio is not None
            and cfg.inner_radius_ratio > 0
        ):
            raise ValidationError(
                "inner_radius_ratio > 0 is only supported for 'donut' charts, not 'pie'.",
                details={"code": "INVALID_WIDGET_CONFIGURATION"},
            )
        validate_columns_exist([cfg.dimension_column], by_name.keys())
        _validate_metric_against_schema(cfg.measure, by_name, label=f"{chart_type.value} measure")
        compile_filter_group(cfg.filters, by_name, settings)
        return cfg.model_dump(mode="json")

    if chart_type == ChartType.HISTOGRAM:
        cfg = _parse_pydantic_config(HistogramChartConfig, configuration)
        _require_non_id_numeric(cfg.column, by_name, "histogram column")
        compile_filter_group(cfg.filters, by_name, settings)
        return cfg.model_dump(mode="json")

    if chart_type == ChartType.SCATTER:
        cfg = _parse_pydantic_config(ScatterChartConfig, configuration)
        if cfg.limit > settings.DASHBOARD_MAX_SCATTER_POINTS:
            raise ValidationError(
                f"Scatter limit cannot exceed {settings.DASHBOARD_MAX_SCATTER_POINTS}.",
                details={"code": "SCATTER_LIMIT_EXCEEDED"},
            )
        _require_non_id_numeric(cfg.x_column, by_name, "scatter x_column")
        _require_non_id_numeric(cfg.y_column, by_name, "scatter y_column")
        if cfg.color_by_column:
            validate_columns_exist([cfg.color_by_column], by_name.keys())
            if by_name[cfg.color_by_column].is_identifier_like:
                raise ValidationError(
                    f"Scatter color_by_column '{cfg.color_by_column}' cannot reference an "
                    "identifier-like column.",
                    details={"code": "IDENTIFIER_COLUMN_EXCLUDED", "column": cfg.color_by_column},
                )
        compile_filter_group(cfg.filters, by_name, settings)
        return cfg.model_dump(mode="json")

    if chart_type == ChartType.HEATMAP:
        cfg = _parse_pydantic_config(HeatmapChartConfig, configuration)
        if cfg.mode == "correlation_matrix":
            assert cfg.columns is not None
            for col in cfg.columns:
                _require_non_id_numeric(col, by_name, "heatmap correlation column")
        else:
            assert cfg.row_column and cfg.column_column and cfg.measure
            validate_columns_exist([cfg.row_column, cfg.column_column], by_name.keys())
            _validate_metric_against_schema(cfg.measure, by_name, label="heatmap measure")
        compile_filter_group(cfg.filters, by_name, settings)
        return cfg.model_dump(mode="json")

    raise ValidationError(
        f"Unsupported chart type: {chart_type}",
        details={"code": "UNSUPPORTED_CHART_TYPE"},
    )


def _resolve_descriptors_for_dataset_version(
    db: Session,
    actor: ActorIdentity,
    storage: StorageBackend,
    settings: Settings,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    dataset_id: uuid.UUID,
    version_id: uuid.UUID | None,
    widget_version_hint: dict[uuid.UUID, uuid.UUID],
    schema_cache: dict[tuple[uuid.UUID, uuid.UUID], dict[str, ColumnDescriptor]],
) -> tuple[uuid.UUID, dict[str, ColumnDescriptor]]:
    ds = DatasetRepository.get_dataset_in_project(
        db,
        workspace_id=workspace_id,
        project_id=project_id,
        dataset_id=dataset_id,
    )
    if ds is None:
        raise NotFoundError(
            f"Filter references a dataset not in this project ({dataset_id}).",
            details={"code": "INVALID_FILTER_MAPPING", "dataset_id": str(dataset_id)},
        )

    resolved_ver_id = version_id or widget_version_hint.get(dataset_id)
    if resolved_ver_id is None:
        latest = DatasetRepository.get_latest_completed_version(
            db, workspace_id=workspace_id, project_id=project_id, dataset_id=dataset_id
        )
        if latest is None:
            raise ValidationError(
                f"Dataset '{ds.name}' has no completed version available for filter binding.",
                details={"code": "INVALID_FILTER_MAPPING", "dataset_id": str(dataset_id)},
            )
        resolved_ver_id = latest.id

    cache_key = (dataset_id, resolved_ver_id)
    if cache_key in schema_cache:
        return resolved_ver_id, schema_cache[cache_key]

    src = resolve_analytical_source(
        db,
        actor,
        storage,
        dataset_id=dataset_id,
        version_id=resolved_ver_id,
        cleaning_run_id=None,
        permission=ProjectPermission.INSPECT_DATA,
    )
    with (
        materialized_storage_file(storage, src.storage_key, settings.CSV_TEMP_DIR) as pq,
        duckdb_connection(settings.CSV_TEMP_DIR) as conn,
    ):
        _descs, by_name = inspect_parquet_descriptors(conn, pq, src.schema_columns_raw)
    schema_cache[cache_key] = by_name
    return resolved_ver_id, by_name


def validate_dashboard_filters(
    db: Session,
    actor: ActorIdentity | None,
    storage: StorageBackend | None,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    filters: list[DashboardFilterSpec],
    settings: Settings,
    widgets: list[Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """Validate multi-dataset filters, column types, operators, defaults & compatibility."""
    if len(filters) > settings.DASHBOARD_MAX_RUNTIME_FILTERS:
        raise ValidationError(
            f"Dashboard cannot configure more than {settings.DASHBOARD_MAX_RUNTIME_FILTERS} "
            "default filters.",
            details={"code": "TOO_MANY_DASHBOARD_FILTERS"},
        )

    assert_config_bounds(
        [f.model_dump(mode="json") for f in filters],
        max_depth=settings.DASHBOARD_MAX_CONFIG_DEPTH,
        max_bytes=settings.DASHBOARD_MAX_CONFIG_BYTES,
        error_code="INVALID_FILTER_MAPPING",
        context="Dashboard default_filters",
    )

    widget_by_id: dict[uuid.UUID, Any] = {}
    widget_version_hint: dict[uuid.UUID, uuid.UUID] = {}
    for w in widgets or []:
        wid = getattr(w, "id", None) or (w.get("id") if isinstance(w, dict) else None)
        dsid = getattr(w, "dataset_id", None) or (
            w.get("dataset_id") if isinstance(w, dict) else None
        )
        verid = getattr(w, "dataset_version_id", None) or (
            w.get("dataset_version_id") if isinstance(w, dict) else None
        )
        if wid is not None:
            wid_uuid = wid if isinstance(wid, uuid.UUID) else uuid.UUID(str(wid))
            widget_by_id[wid_uuid] = w
        if dsid is not None and verid is not None:
            ds_u = dsid if isinstance(dsid, uuid.UUID) else uuid.UUID(str(dsid))
            ver_u = verid if isinstance(verid, uuid.UUID) else uuid.UUID(str(verid))
            widget_version_hint.setdefault(ds_u, ver_u)

    seen_ids: set[str] = set()
    schema_cache: dict[tuple[uuid.UUID, uuid.UUID], dict[str, ColumnDescriptor]] = {}
    compatibility_report: list[dict[str, Any]] = []
    warnings: list[str] = []

    for f in filters:
        if f.filter_id in seen_ids:
            raise ValidationError(
                f"Duplicate dashboard filter_id '{f.filter_id}'.",
                details={"code": "DUPLICATE_FILTER_ID"},
            )
        seen_ids.add(f.filter_id)

        mapped_families: dict[uuid.UUID, tuple[str, ColumnDescriptor]] = {}
        seen_ds: set[uuid.UUID] = set()
        for mapping in f.mappings:
            if mapping.dataset_id in seen_ds:
                raise ValidationError(
                    f"Filter '{f.filter_id}' defines duplicate mapping for dataset "
                    f"'{mapping.dataset_id}'.",
                    details={"code": "INVALID_FILTER_MAPPING", "filter_id": f.filter_id},
                )
            seen_ds.add(mapping.dataset_id)

            if actor is not None and storage is not None:
                _ver_id, by_name = _resolve_descriptors_for_dataset_version(
                    db,
                    actor,
                    storage,
                    settings,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    dataset_id=mapping.dataset_id,
                    version_id=mapping.dataset_version_id,
                    widget_version_hint=widget_version_hint,
                    schema_cache=schema_cache,
                )
                if mapping.column not in by_name:
                    raise ValidationError(
                        f"Filter '{f.filter_id}' column '{mapping.column}' does not exist in "
                        f"dataset '{mapping.dataset_id}'.",
                        details={
                            "code": "INVALID_FIELD_BINDING",
                            "filter_id": f.filter_id,
                            "column": mapping.column,
                        },
                    )
                desc = by_name[mapping.column]
                fam = descriptor_filter_family(desc)
                mapped_families[mapping.dataset_id] = (fam, desc)

                allowed_ops = _FILTER_OPS_BY_FAMILY[fam]
                ops_to_check = list(f.allowed_operators or [f.operator])
                if f.operator not in ops_to_check:
                    ops_to_check.append(f.operator)
                for op in ops_to_check:
                    if op not in allowed_ops:
                        raise ValidationError(
                            f"Filter '{f.filter_id}' operator '{op.value}' is incompatible with "
                            f"{fam} column '{mapping.column}'.",
                            details={
                                "code": "INVALID_FILTER_MAPPING",
                                "filter_id": f.filter_id,
                                "column": mapping.column,
                            },
                        )

                if f.filter_type and f.filter_type != "auto" and f.filter_type != fam:
                    raise ValidationError(
                        f"Filter '{f.filter_id}' declared filter_type='{f.filter_type}', which "
                        f"is incompatible with mapped '{fam}' column '{mapping.column}'.",
                        details={"code": "INVALID_FILTER_MAPPING", "filter_id": f.filter_id},
                    )

                if (
                    f.default_value is not None
                    or f.default_values is not None
                    or f.operator in (FilterOperator.IS_NULL, FilterOperator.IS_NOT_NULL)
                ):
                    compile_filter_group(
                        FilterGroup(
                            logic="AND",
                            conditions=[
                                FilterRule(
                                    column=mapping.column,
                                    operator=f.operator,
                                    value=f.default_value,
                                    values=f.default_values,
                                )
                            ],
                        ),
                        by_name,
                        settings,
                    )
            else:
                ds = DatasetRepository.get_dataset_in_project(
                    db,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    dataset_id=mapping.dataset_id,
                )
                if ds is None:
                    raise NotFoundError(
                        f"Filter '{f.filter_id}' references a dataset not in this project."
                    )

        if mapped_families:
            distinct_families = {fam for fam, _ in mapped_families.values()}
            if len(distinct_families) > 1:
                raise ValidationError(
                    f"Filter '{f.filter_id}' maps incompatible column types across datasets: "
                    f"{sorted(distinct_families)}.",
                    details={"code": "INVALID_FILTER_MAPPING", "filter_id": f.filter_id},
                )

        if f.target_widget_ids is not None:
            for tgt_wid in f.target_widget_ids:
                if tgt_wid not in widget_by_id:
                    raise ValidationError(
                        f"Filter '{f.filter_id}' targets widget '{tgt_wid}' not on this dashboard.",
                        details={"code": "INVALID_FILTER_MAPPING", "filter_id": f.filter_id},
                    )
                tgt_w = widget_by_id[tgt_wid]
                tgt_dsid = getattr(tgt_w, "dataset_id", None) or (
                    tgt_w.get("dataset_id") if isinstance(tgt_w, dict) else None
                )
                tgt_ds_uuid = (
                    tgt_dsid
                    if isinstance(tgt_dsid, uuid.UUID)
                    else (uuid.UUID(str(tgt_dsid)) if tgt_dsid else None)
                )
                if tgt_ds_uuid is None or tgt_ds_uuid not in seen_ds:
                    raise ValidationError(
                        f"Filter '{f.filter_id}' cannot target widget '{tgt_wid}' because its "
                        "dataset is not explicitly mapped.",
                        details={"code": "INVALID_FILTER_MAPPING", "filter_id": f.filter_id},
                    )

        # Compute per-widget compatibility summary
        compatible_ids: list[str] = []
        incompatible: list[dict[str, Any]] = []
        for wid_u, w in widget_by_id.items():
            w_title = getattr(w, "title", None) or (w.get("title") if isinstance(w, dict) else "")
            w_ds = getattr(w, "dataset_id", None) or (
                w.get("dataset_id") if isinstance(w, dict) else None
            )
            w_ds_u = (
                w_ds if isinstance(w_ds, uuid.UUID) else (uuid.UUID(str(w_ds)) if w_ds else None)
            )
            if w_ds_u is None:
                incompatible.append(
                    {
                        "widget_id": str(wid_u),
                        "title": w_title,
                        "reason": "Static widget has no dataset source.",
                    }
                )
            elif w_ds_u not in seen_ds:
                incompatible.append(
                    {
                        "widget_id": str(wid_u),
                        "title": w_title,
                        "reason": "Widget dataset has no explicit mapping in filter.",
                    }
                )
            elif f.target_widget_ids is not None and wid_u not in set(f.target_widget_ids):
                incompatible.append(
                    {
                        "widget_id": str(wid_u),
                        "title": w_title,
                        "reason": "Excluded by filter target_widget_ids.",
                    }
                )
            else:
                compatible_ids.append(str(wid_u))

        compatibility_report.append(
            {
                "filter_id": f.filter_id,
                "label": f.label,
                "compatible_widget_ids": compatible_ids,
                "incompatible_widgets": incompatible,
            }
        )

    return [f.model_dump(mode="json") for f in filters], compatibility_report, warnings


def validate_dashboard_default_filters(
    db: Session,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    filters: list[DashboardFilterSpec],
    settings: Settings,
    *,
    actor: ActorIdentity | None = None,
    storage: StorageBackend | None = None,
    widgets: list[Any] | None = None,
) -> list[dict[str, Any]]:
    """Backward-compatible wrapper returning normalized default_filters payload."""
    normalized, _compat, _warnings = validate_dashboard_filters(
        db,
        actor,
        storage,
        workspace_id=workspace_id,
        project_id=project_id,
        filters=filters,
        settings=settings,
        widgets=widgets,
    )
    return normalized
