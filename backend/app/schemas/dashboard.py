"""Pydantic v2 validation schemas for dashboards, widgets, layouts, revisions, and widget data."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.enums import ChartType, DashboardStatus, QualitySeverity, WidgetType
from app.schemas.analytics import (
    AggregationFunction,
    AggregationMetricSpec,
    FilterGroup,
    FilterOperator,
    TrendGranularity,
)
from app.schemas.dashboard_customization import (
    DashboardBreakpointsConfig,
    DashboardThemeConfig,
    NumericThresholdRule,
    TableColumnConfig,
    TableConditionalRule,
    ValidationIssueItem,
    assert_safe_text,
)


class LayoutGridConfig(BaseModel):
    """Library-agnostic responsive grid configuration (defaults to 12-column desktop layout)."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = Field(default=2, ge=1, le=10)
    columns: int = Field(default=12, ge=4, le=24)
    row_height: int = Field(default=80, ge=30, le=240)
    allow_overlap: bool = False
    gap_px: int = Field(default=16, ge=0, le=64)
    breakpoints: DashboardBreakpointsConfig | None = None

    @model_validator(mode="after")
    def sync_breakpoints(self) -> LayoutGridConfig:
        if self.breakpoints is None:
            from app.schemas.dashboard_customization import BreakpointGridConfig

            self.breakpoints = DashboardBreakpointsConfig(
                lg=BreakpointGridConfig(
                    columns=self.columns,
                    row_height=self.row_height,
                    allow_overlap=self.allow_overlap,
                    gap_px=self.gap_px,
                ),
            )
        else:
            # Keep desktop lg canonical fields aligned with top-level layout fields
            if "columns" in self.model_fields_set and "breakpoints" not in self.model_fields_set:
                self.breakpoints.lg.columns = self.columns
            else:
                self.columns = self.breakpoints.lg.columns
                self.row_height = self.breakpoints.lg.row_height
                self.allow_overlap = self.breakpoints.lg.allow_overlap
                self.gap_px = self.breakpoints.lg.gap_px
        return self


class DashboardFilterMapping(BaseModel):
    """Explicit column target mapping for a dashboard-level filter in one dataset."""

    model_config = ConfigDict(extra="forbid")

    dataset_id: uuid.UUID
    dataset_version_id: uuid.UUID | None = None
    column: str = Field(min_length=1, max_length=255)


class DashboardFilterSpec(BaseModel):
    """Shared dashboard filter contract mapped safely to specific dataset columns."""

    model_config = ConfigDict(extra="forbid")

    filter_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z_][A-Za-z0-9_.-]{0,63}$")
    label: str = Field(min_length=1, max_length=120)
    filter_type: Literal["text", "number", "date", "boolean", "auto"] | None = None
    operator: FilterOperator
    allowed_operators: list[FilterOperator] | None = Field(
        default=None, min_length=1, max_length=14
    )
    default_value: Any = None
    default_values: list[Any] | None = None
    mappings: list[DashboardFilterMapping] = Field(min_length=1, max_length=20)
    target_widget_ids: list[uuid.UUID] | None = Field(default=None, max_length=24)
    allow_runtime_override: bool = True

    @model_validator(mode="after")
    def validate_operators(self) -> DashboardFilterSpec:
        assert_safe_text(self.label, field_name="label")
        if self.allowed_operators is not None and self.operator not in self.allowed_operators:
            raise ValueError(
                f"Default filter operator '{self.operator.value}' must be included in "
                "allowed_operators."
            )
        return self


class WidgetSourceSpec(BaseModel):
    """Explicit dataset version + optional COMPLETED cleaning run lineage for a widget."""

    model_config = ConfigDict(extra="forbid")

    dataset_id: uuid.UUID | None = None
    dataset_version_id: uuid.UUID | None = None
    cleaning_run_id: uuid.UUID | None = None
    allowed_filter_columns: list[str] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def validate_source_pair(self) -> WidgetSourceSpec:
        if (self.dataset_id is None) != (self.dataset_version_id is None):
            raise ValueError(
                "dataset_id and dataset_version_id must either both be provided or both omitted."
            )
        if self.cleaning_run_id is not None and self.dataset_id is None:
            raise ValueError("cleaning_run_id requires dataset_id and dataset_version_id.")
        return self


class KPIComparisonSpec(BaseModel):
    """Optional KPI comparison target or temporal previous-period setting."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["fixed_target", "previous_period"] = "fixed_target"
    target_value: float | None = None
    label: str | None = Field(default=None, max_length=80)
    date_column: str | None = Field(default=None, min_length=1, max_length=255)
    granularity: TrendGranularity = TrendGranularity.MONTH
    trend_polarity: Literal["higher_is_better", "lower_is_better", "neutral"] = "higher_is_better"

    @model_validator(mode="after")
    def check_safe_label(self) -> KPIComparisonSpec:
        assert_safe_text(self.label, field_name="comparison.label")
        return self


class KPIWidgetConfig(BaseModel):
    """Configuration for KPI / Metric summary cards."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = Field(default=2, ge=1, le=10)
    metric: AggregationMetricSpec
    comparison: KPIComparisonSpec | None = None
    filters: FilterGroup | None = None
    number_format: Literal["number", "percent", "compact"] = "number"
    conditional_thresholds: list[NumericThresholdRule] = Field(default_factory=list, max_length=5)


class TableWidgetConfig(BaseModel):
    """Configuration for bounded paginated data table widgets."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = Field(default=2, ge=1, le=10)
    columns: list[str] = Field(min_length=1, max_length=25)
    sort_by: str | None = Field(default=None, min_length=1, max_length=255)
    sort_order: Literal["asc", "desc"] = "asc"
    page_size: int = Field(default=20, ge=1, le=100)
    filters: FilterGroup | None = None
    column_options: dict[str, TableColumnConfig] = Field(default_factory=dict)
    show_row_numbers: bool = False
    conditional_rules: list[TableConditionalRule] = Field(default_factory=list, max_length=5)

    @model_validator(mode="after")
    def validate_columns_and_visibility(self) -> TableWidgetConfig:
        if len(set(self.columns)) != len(self.columns):
            raise ValueError("Table columns list cannot contain duplicates.")
        col_set = set(self.columns)
        for opt_col in self.column_options:
            if opt_col not in col_set:
                raise ValueError(
                    f"Table column_options references '{opt_col}' which is not in columns."
                )
        visible_count = sum(
            1
            for col in self.columns
            if self.column_options.get(col) is None or self.column_options[col].visible
        )
        if visible_count == 0:
            raise ValueError("Table widget must keep at least one column visible.")
        return self


class BarChartConfig(BaseModel):
    """Configuration for vertical, horizontal, grouped, or stacked bar charts."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = Field(default=2, ge=1, le=10)
    variant: Literal["vertical", "horizontal", "grouped", "stacked"] = "vertical"
    dimension_column: str = Field(min_length=1, max_length=255)
    series_column: str | None = Field(default=None, min_length=1, max_length=255)
    measures: list[AggregationMetricSpec] = Field(min_length=1, max_length=5)
    series_labels: dict[str, str] = Field(default_factory=dict, max_length=20)
    sort_by: str | None = Field(default=None, min_length=1, max_length=80)
    sort_order: Literal["asc", "desc"] = "desc"
    category_order: Literal["metric_desc", "metric_asc", "label_asc", "label_desc"] | None = None
    show_data_labels: bool = False
    normalize_stacked_percentage: bool = False
    limit: int = Field(default=15, ge=1, le=50)
    filters: FilterGroup | None = None

    @model_validator(mode="after")
    def validate_variant(self) -> BarChartConfig:
        if self.variant in ("grouped", "stacked"):
            if not self.series_column:
                raise ValueError(f"Bar variant '{self.variant}' requires 'series_column'.")
            if self.series_column == self.dimension_column:
                raise ValueError("series_column must differ from dimension_column.")
        elif self.series_column is not None:
            raise ValueError(
                f"Bar variant '{self.variant}' does not support 'series_column'; use "
                "'grouped' or 'stacked'."
            )
        if self.normalize_stacked_percentage and self.variant != "stacked":
            raise ValueError("normalize_stacked_percentage=true requires variant='stacked'.")
        for k, label in self.series_labels.items():
            assert_safe_text(label, field_name=f"series_labels[{k}]")
        return self


class LineAreaChartConfig(BaseModel):
    """Configuration for line and area charts (time-series or ordered categories)."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = Field(default=2, ge=1, le=10)
    mode: Literal["time_series", "category"] = "time_series"
    date_column: str | None = Field(default=None, min_length=1, max_length=255)
    granularity: TrendGranularity | None = None
    missing_periods: Literal["omit", "null", "zero"] | None = None
    dimension_column: str | None = Field(default=None, min_length=1, max_length=255)
    group_by_column: str | None = Field(default=None, min_length=1, max_length=255)
    measures: list[AggregationMetricSpec] = Field(min_length=1, max_length=5)
    series_labels: dict[str, str] = Field(default_factory=dict, max_length=20)
    category_order: Literal["natural", "label_asc", "label_desc", "metric_desc"] | None = None
    smooth_curve: bool = False
    show_points: bool = True
    stacked: bool = False
    limit: int = Field(default=50, ge=1, le=200)
    filters: FilterGroup | None = None

    @model_validator(mode="after")
    def validate_axes(self) -> LineAreaChartConfig:
        if self.mode == "time_series":
            if not self.date_column:
                raise ValueError("mode='time_series' requires 'date_column'.")
            if self.dimension_column is not None:
                raise ValueError("dimension_column is not allowed in mode='time_series'.")
            if self.group_by_column and self.group_by_column == self.date_column:
                raise ValueError("group_by_column must differ from date_column.")
            if self.granularity is None:
                self.granularity = TrendGranularity.MONTH
            if self.missing_periods is None:
                self.missing_periods = "omit"
        else:
            if not self.dimension_column:
                raise ValueError("mode='category' requires 'dimension_column'.")
            if self.date_column is not None:
                raise ValueError("date_column is not allowed in mode='category'.")
            if self.granularity is not None or self.missing_periods is not None:
                raise ValueError(
                    "Time-series options ('granularity', 'missing_periods') require "
                    "mode='time_series' and a temporal column."
                )
        for k, label in self.series_labels.items():
            assert_safe_text(label, field_name=f"series_labels[{k}]")
        return self


class PieDonutChartConfig(BaseModel):
    """Configuration for bounded pie and donut breakdown charts."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = Field(default=2, ge=1, le=10)
    dimension_column: str = Field(min_length=1, max_length=255)
    measure: AggregationMetricSpec
    max_slices: int = Field(default=8, ge=2, le=12)
    group_other_slices: bool = True
    other_label: str = Field(default="Other", min_length=1, max_length=40)
    sort_slices: Literal["value_desc", "value_asc", "label_asc"] = "value_desc"
    inner_radius_ratio: float | None = Field(default=None, ge=0.0, le=0.85)
    filters: FilterGroup | None = None

    @model_validator(mode="after")
    def check_labels(self) -> PieDonutChartConfig:
        assert_safe_text(self.other_label, field_name="other_label")
        return self


class HistogramChartConfig(BaseModel):
    """Configuration for numeric equal-width histogram distributions."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = Field(default=2, ge=1, le=10)
    column: str = Field(min_length=1, max_length=255)
    bins: int = Field(default=10, ge=2, le=50)
    density_mode: Literal["count", "relative_frequency"] = "count"
    show_mean_line: bool = False
    show_median_line: bool = False
    filters: FilterGroup | None = None


class ScatterChartConfig(BaseModel):
    """Configuration for bounded two-axis numerical scatter plots."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = Field(default=2, ge=1, le=10)
    x_column: str = Field(min_length=1, max_length=255)
    y_column: str = Field(min_length=1, max_length=255)
    color_by_column: str | None = Field(default=None, min_length=1, max_length=255)
    show_regression_summary: bool = True
    point_radius: int = Field(default=4, ge=2, le=12)
    opacity: float = Field(default=0.8, ge=0.1, le=1.0)
    limit: int = Field(default=250, ge=10, le=500)
    filters: FilterGroup | None = None

    @model_validator(mode="after")
    def validate_axes(self) -> ScatterChartConfig:
        if self.x_column == self.y_column:
            raise ValueError("Scatter x_column and y_column must be distinct.")
        return self


class HeatmapChartConfig(BaseModel):
    """Configuration for correlation matrix or grouped cross-tab heatmaps."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = Field(default=2, ge=1, le=10)
    mode: Literal["correlation_matrix", "grouped_matrix"] = "grouped_matrix"
    columns: list[str] | None = Field(default=None, min_length=2, max_length=12)
    correlation_method: Literal["pearson", "spearman"] = "pearson"
    row_column: str | None = Field(default=None, min_length=1, max_length=255)
    column_column: str | None = Field(default=None, min_length=1, max_length=255)
    measure: AggregationMetricSpec | None = None
    color_scale: Literal["sequential", "diverging"] = "diverging"
    show_cell_values: bool = True
    limit: int = Field(default=100, ge=4, le=200)
    filters: FilterGroup | None = None

    @model_validator(mode="after")
    def validate_heatmap_mode(self) -> HeatmapChartConfig:
        if self.mode == "correlation_matrix":
            if not self.columns or len(self.columns) < 2:
                raise ValueError("mode='correlation_matrix' requires at least 2 numeric columns.")
        else:
            if not self.row_column or not self.column_column or self.measure is None:
                raise ValueError(
                    "mode='grouped_matrix' requires row_column, column_column, and measure."
                )
            if self.row_column == self.column_column:
                raise ValueError("Heatmap row_column and column_column must be distinct.")
        return self


class QualityWidgetConfig(BaseModel):
    """Configuration for displaying Phase 4 data quality summaries."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = Field(default=2, ge=1, le=10)
    max_issues: int = Field(default=10, ge=1, le=25)
    min_severity: QualitySeverity = QualitySeverity.INFO
    visible_severities: list[QualitySeverity] | None = Field(
        default=None, min_length=1, max_length=5
    )
    include_remediation_hints: bool = True


class TextSummaryBinding(BaseModel):
    """Deterministic Phase 5 aggregate metric optionally attached to a Text/Insight widget."""

    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=80)
    column: str | None = Field(default=None, min_length=1, max_length=255)
    function: AggregationFunction

    @model_validator(mode="after")
    def validate_binding(self) -> TextSummaryBinding:
        assert_safe_text(self.label, field_name="label")
        if self.function != AggregationFunction.COUNT and not self.column:
            raise ValueError(f"Summary binding function '{self.function.value}' requires 'column'.")
        return self


class TextInsightWidgetConfig(BaseModel):
    """Configuration for manual narrative text paired with optional deterministic summaries."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = Field(default=2, ge=1, le=10)
    content: str = Field(min_length=1, max_length=4000)
    content_format: Literal["plain_text", "markdown_safe"] = "plain_text"
    alignment: Literal["left", "center", "right"] = "left"
    summary_bindings: list[TextSummaryBinding] = Field(default_factory=list, max_length=5)
    filters: FilterGroup | None = None

    @model_validator(mode="after")
    def validate_safe_narrative(self) -> TextInsightWidgetConfig:
        assert_safe_text(self.content, field_name="content")
        return self


class DashboardWidgetCreateRequest(BaseModel):
    """Payload to add or define a validated dashboard widget."""

    title: str = Field(min_length=1, max_length=150)
    description: str | None = Field(default=None, max_length=500)
    widget_type: WidgetType
    chart_type: ChartType | None = None
    position_x: int = Field(default=0, ge=0, le=23)
    position_y: int = Field(default=0, ge=0, le=500)
    width: int = Field(default=6, ge=1, le=24)
    height: int = Field(default=4, ge=1, le=24)
    display_order: int = Field(default=0, ge=0, le=1000)
    is_visible: bool = True
    data_source: WidgetSourceSpec = Field(default_factory=WidgetSourceSpec)
    configuration: dict[str, Any] = Field(default_factory=dict)
    display_options: dict[str, Any] = Field(default_factory=dict)
    expected_version: int | None = Field(default=None, ge=1)


class DashboardWidgetUpdateRequest(BaseModel):
    """Partial update payload for an existing draft dashboard widget."""

    title: str | None = Field(default=None, min_length=1, max_length=150)
    description: str | None = Field(default=None, max_length=500)
    widget_type: WidgetType | None = None
    chart_type: ChartType | None = None
    position_x: int | None = Field(default=None, ge=0, le=23)
    position_y: int | None = Field(default=None, ge=0, le=500)
    width: int | None = Field(default=None, ge=1, le=24)
    height: int | None = Field(default=None, ge=1, le=24)
    display_order: int | None = Field(default=None, ge=0, le=1000)
    is_visible: bool | None = None
    data_source: WidgetSourceSpec | None = None
    configuration: dict[str, Any] | None = None
    display_options: dict[str, Any] | None = None
    expected_version: int | None = Field(default=None, ge=1)


class WidgetReorderItem(BaseModel):
    """Reordering & optional grid repositioning entry for one widget."""

    widget_id: uuid.UUID
    display_order: int = Field(ge=0, le=1000)
    position_x: int | None = Field(default=None, ge=0, le=23)
    position_y: int | None = Field(default=None, ge=0, le=500)
    width: int | None = Field(default=None, ge=1, le=24)
    height: int | None = Field(default=None, ge=1, le=24)


class DashboardReorderRequest(BaseModel):
    """Batch widget reorder/reposition request with optimistic concurrency token."""

    items: list[WidgetReorderItem] = Field(min_length=1, max_length=60)
    expected_version: int | None = Field(default=None, ge=1)


class DashboardRecommendRequest(BaseModel):
    """Request automatic widget recommendations without persisting a dashboard."""

    dataset_id: uuid.UUID
    dataset_version_id: uuid.UUID
    cleaning_run_id: uuid.UUID | None = None
    preferred_sections: list[str] | None = Field(default=None, max_length=12)
    max_widgets: int = Field(default=10, ge=1, le=24)


class DashboardGenerateRequest(BaseModel):
    """Generate and persist a DRAFT dashboard automatically from a verified dataset source."""

    dataset_id: uuid.UUID
    dataset_version_id: uuid.UUID
    cleaning_run_id: uuid.UUID | None = None
    name: str = Field(min_length=2, max_length=150)
    description: str | None = Field(default=None, max_length=1000)
    preferred_sections: list[str] | None = Field(default=None, max_length=12)
    max_widgets: int = Field(default=10, ge=1, le=24)
    layout_preferences: LayoutGridConfig = Field(default_factory=LayoutGridConfig)


class DashboardCreateRequest(BaseModel):
    """Create a custom DRAFT dashboard with optional initial widgets."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2, max_length=150)
    description: str | None = Field(default=None, max_length=1000)
    layout_config: LayoutGridConfig = Field(default_factory=LayoutGridConfig)
    theme_config: DashboardThemeConfig | dict[str, Any] = Field(default_factory=dict)
    default_filters: list[DashboardFilterSpec] = Field(default_factory=list, max_length=15)
    metadata: dict[str, Any] = Field(default_factory=dict)
    widgets: list[DashboardWidgetCreateRequest] = Field(default_factory=list, max_length=24)


class DashboardPreviewRequest(BaseModel):
    """Validate and preview widget data + layout without persisting anything."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2, max_length=150)
    description: str | None = Field(default=None, max_length=1000)
    layout_config: LayoutGridConfig = Field(default_factory=LayoutGridConfig)
    theme_config: DashboardThemeConfig | dict[str, Any] = Field(default_factory=dict)
    default_filters: list[DashboardFilterSpec] = Field(default_factory=list, max_length=15)
    widgets: list[DashboardWidgetCreateRequest] = Field(min_length=1, max_length=24)


class DashboardUpdateRequest(BaseModel):
    """Update draft dashboard metadata, layout, theme, or shared filters."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=2, max_length=150)
    description: str | None = Field(default=None, max_length=1000)
    layout_config: LayoutGridConfig | None = None
    theme_config: DashboardThemeConfig | dict[str, Any] | None = None
    default_filters: list[DashboardFilterSpec] | None = Field(default=None, max_length=15)
    metadata: dict[str, Any] | None = None
    expected_version: int | None = Field(default=None, ge=1)


class DashboardDuplicateRequest(BaseModel):
    """Duplicate an accessible dashboard into a new DRAFT copy."""

    name: str = Field(min_length=2, max_length=150)
    description: str | None = Field(default=None, max_length=1000)


class DashboardPublishRequest(BaseModel):
    """Publish current validated dashboard state into an immutable published revision."""

    change_summary: str = Field(
        default="Published dashboard snapshot", min_length=1, max_length=255
    )
    expected_version: int | None = Field(default=None, ge=1)


class DashboardWidgetResponse(BaseModel):
    """Serialized dashboard widget descriptor."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    dashboard_id: uuid.UUID
    dataset_id: uuid.UUID | None = None
    dataset_version_id: uuid.UUID | None = None
    cleaning_run_id: uuid.UUID | None = None
    expected_source_checksum: str | None = None
    title: str
    description: str | None = None
    widget_type: WidgetType
    chart_type: ChartType | None = None
    position_x: int
    position_y: int
    width: int
    height: int
    display_order: int
    configuration: dict[str, Any]
    data_source_config: dict[str, Any]
    display_options: dict[str, Any]
    is_visible: bool
    responsive_layout: dict[str, Any] | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class DashboardSummaryResponse(BaseModel):
    """Lightweight dashboard representation for project listings."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    name: str
    description: str | None = None
    status: DashboardStatus
    visibility: str
    version_number: int
    published_revision_id: uuid.UUID | None = None
    published_revision_number: int | None = None
    created_by: uuid.UUID
    updated_by: uuid.UUID
    created_at: datetime
    updated_at: datetime
    published_at: datetime | None = None
    archived_at: datetime | None = None


class DashboardDetailResponse(DashboardSummaryResponse):
    """Full dashboard view including layout, theme, filters, interactions, and ordered widgets."""

    config_schema_version: int = 2
    layout_config: dict[str, Any]
    theme_config: dict[str, Any]
    default_filters: list[dict[str, Any]]
    interactions: list[dict[str, Any]] = []
    metadata: dict[str, Any]
    widgets: list[DashboardWidgetResponse]
    serving_snapshot: Literal["draft", "published"] = "draft"
    generation_summary: dict[str, Any] | None = None


class DashboardRevisionResponse(BaseModel):
    """Immutable dashboard revision record."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    dashboard_id: uuid.UUID
    revision_number: int
    change_summary: str
    is_published_snapshot: bool
    layout_config: dict[str, Any]
    theme_config: dict[str, Any]
    default_filters: list[dict[str, Any]]
    widgets_snapshot: list[dict[str, Any]]
    created_by: uuid.UUID
    published_at: datetime | None = None
    created_at: datetime


class RecommendedWidgetResponse(BaseModel):
    """Single recommended widget ready for generation or inspection."""

    section: str
    title: str
    description: str
    widget_type: WidgetType
    chart_type: ChartType | None = None
    position_x: int
    position_y: int
    width: int
    height: int
    display_order: int
    data_source: WidgetSourceSpec
    configuration: dict[str, Any]
    display_options: dict[str, Any]
    reason: str
    warnings: list[str] = []
    ready_to_generate: bool = True


class DashboardRecommendResponse(BaseModel):
    """Non-persisted automatic widget recommendations for a dataset source."""

    project_id: uuid.UUID
    dataset_id: uuid.UUID
    dataset_version_id: uuid.UUID
    cleaning_run_id: uuid.UUID | None = None
    source_kind: Literal["dataset_version", "cleaning_run"]
    source_checksum_sha256: str
    can_generate: bool
    sections_available: list[str]
    layout_config: LayoutGridConfig
    recommendations: list[RecommendedWidgetResponse]
    warnings: list[str] = []


class WidgetDataResponse(BaseModel):
    """Structured widget query result ready for future UI rendering."""

    dashboard_id: uuid.UUID | None = None
    widget_id: uuid.UUID | None = None
    title: str
    widget_type: WidgetType
    chart_type: ChartType | None = None
    data_schema: dict[str, Any]
    labels: list[Any] = []
    series: list[dict[str, Any]] = []
    values: list[Any] = []
    rows: list[dict[str, Any]] = []
    metadata: dict[str, Any] = {}
    source_info: dict[str, Any] = {}
    applied_filters: dict[str, Any] = {}
    warnings: list[str] = []
    execution_metadata: dict[str, Any] = {}


class DashboardPreviewResponse(BaseModel):
    """Non-persisted dashboard preview with layout, filter, interaction & per-widget previews."""

    validated_config: dict[str, Any]
    layout_validation: dict[str, Any]
    widget_validations: list[dict[str, Any]]
    filter_compatibility: list[dict[str, Any]] = []
    interaction_validation: dict[str, Any] | None = None
    issues: list[ValidationIssueItem] = []
    widget_previews: list[WidgetDataResponse]
    warnings: list[str] = []
    safe_to_save: bool
