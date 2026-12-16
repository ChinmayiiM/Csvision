"""Strict schema-versioned Phase 7 dashboard customization, layout, theme, and interaction DTOs."""

from __future__ import annotations

import json
import re
import uuid
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.exceptions import ValidationError
from app.models.enums import ChartType, WidgetType
from app.schemas.analytics import AggregationFunction, FilterOperator

HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
DANGEROUS_MARKUP_RE = re.compile(
    r"(<\s*script|<\s*iframe|javascript:|expression\s*\(|url\s*\(|onerror\s*=|onload\s*=|\{\{|\$\{)",
    re.IGNORECASE,
)

ThemePresetLiteral = Literal["minimal", "professional", "compact", "analytical"]
FontFamilyLiteral = Literal[
    "system_sans",
    "inter",
    "ibm_plex_sans",
    "jetbrains_mono",
    "serif",
]
DateDisplayFormat = Literal["iso", "short", "medium", "long", "month_year", "year_only"]
NullDisplayMode = Literal["omit", "dash", "zero", "empty_label", "custom"]
ToneLiteral = Literal["positive", "warning", "negative", "neutral"]


def assert_safe_text(value: str | None, *, field_name: str = "value") -> str | None:
    """Reject script, HTML/iframe, inline CSS expression, or executable template tokens."""
    if value is None:
        return None
    if DANGEROUS_MARKUP_RE.search(value):
        raise ValueError(f"Disallowed markup, CSS expression, or template token in '{field_name}'.")
    return value


def assert_hex_color(value: str | None, *, field_name: str = "color") -> str | None:
    """Require strict #RRGGBB hex notation (blocks arbitrary CSS strings)."""
    if value is None:
        return None
    cleaned = value.strip()
    if not HEX_COLOR_RE.match(cleaned):
        raise ValueError(f"'{field_name}' must be a valid 6-digit hex color code (e.g. #2563EB).")
    return cleaned.upper()


def _measure_depth(value: Any, current: int = 0) -> int:
    if isinstance(value, dict):
        if not value:
            return current + 1
        return max(_measure_depth(v, current + 1) for v in value.values())
    if isinstance(value, list):
        if not value:
            return current + 1
        return max(_measure_depth(v, current + 1) for v in value)
    return current


def assert_config_bounds(
    payload: Any,
    *,
    max_depth: int,
    max_bytes: int,
    error_code: str,
    context: str,
) -> None:
    """Enforce bounded JSON nesting depth and UTF-8 serialized byte size."""
    depth = _measure_depth(payload)
    if depth > max_depth:
        raise ValidationError(
            f"{context} exceeds maximum configuration nesting depth ({depth} > {max_depth}).",
            details={"code": error_code, "depth": depth, "max_depth": max_depth},
        )
    serialized = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(serialized) > max_bytes:
        raise ValidationError(
            f"{context} exceeds max config size ({len(serialized)} > {max_bytes} bytes).",
            details={"code": error_code, "size_bytes": len(serialized), "max_bytes": max_bytes},
        )


# ---------------------------------------------------------------------------
# Number, Date, Conditional, Axis, Legend, Tooltip & Table Presentation Configs
# ---------------------------------------------------------------------------


class NumberFormatConfig(BaseModel):
    """Strict numeric formatting instructions (display-only, deterministic)."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["number", "decimal", "percent", "compact", "currency_symbol"] = "number"
    decimals: int = Field(default=2, ge=0, le=6)
    thousands_separator: bool = True
    prefix: str | None = Field(default=None, max_length=16)
    suffix: str | None = Field(default=None, max_length=16)

    @field_validator("prefix", "suffix")
    @classmethod
    def check_safe_affix(cls, v: str | None, info: Any) -> str | None:
        return assert_safe_text(v, field_name=info.field_name)


class AxisConfig(BaseModel):
    """Chart axis label, formatting, and gridline display preferences."""

    model_config = ConfigDict(extra="forbid")

    label: str | None = Field(default=None, max_length=100)
    format: str | None = Field(default=None, max_length=40)
    show_gridlines: bool = True
    start_at_zero: bool | None = None

    @field_validator("label", "format")
    @classmethod
    def check_safe_axis_text(cls, v: str | None, info: Any) -> str | None:
        return assert_safe_text(v, field_name=info.field_name)


class LegendConfig(BaseModel):
    """Chart legend visibility and placement configuration."""

    model_config = ConfigDict(extra="forbid")

    visible: bool = True
    position: Literal["top", "bottom", "left", "right"] = "bottom"


class TooltipConfig(BaseModel):
    """Hover tooltip visibility and relative-percentage options."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    show_percentage: bool = False


class EmptyStateConfig(BaseModel):
    """Widget empty-state presentation text."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, max_length=120)
    message: str | None = Field(default=None, max_length=300)
    show_placeholder: bool = True

    @field_validator("title", "message")
    @classmethod
    def check_safe_empty_state(cls, v: str | None, info: Any) -> str | None:
        return assert_safe_text(v, field_name=info.field_name)


class NumericThresholdRule(BaseModel):
    """Conditional presentation threshold for KPI values."""

    model_config = ConfigDict(extra="forbid")

    operator: Literal["gt", "gte", "lt", "lte", "between"]
    value: float | None = None
    values: list[float] | None = Field(default=None, min_length=2, max_length=2)
    tone: ToneLiteral
    label: str | None = Field(default=None, max_length=80)

    @field_validator("label")
    @classmethod
    def check_safe_label(cls, v: str | None) -> str | None:
        return assert_safe_text(v, field_name="label")

    @model_validator(mode="after")
    def validate_rule_bounds(self) -> NumericThresholdRule:
        if self.operator == "between":
            if not self.values or len(self.values) != 2 or self.values[0] > self.values[1]:
                raise ValueError(
                    "Threshold operator 'between' requires 2 ordered numeric values [low, high]."
                )
        elif self.value is None:
            raise ValueError(f"Threshold operator '{self.operator}' requires 'value'.")
        return self


class TableColumnConfig(BaseModel):
    """Per-column display, visibility, label, and formatting overrides for Table widgets."""

    model_config = ConfigDict(extra="forbid")

    label: str | None = Field(default=None, max_length=120)
    visible: bool = True
    align: Literal["left", "center", "right"] | None = None
    number_format: NumberFormatConfig | None = None
    date_format: DateDisplayFormat | None = None
    null_display: NullDisplayMode | None = None
    width_px: int | None = Field(default=None, ge=40, le=600)

    @field_validator("label")
    @classmethod
    def check_safe_col_label(cls, v: str | None) -> str | None:
        return assert_safe_text(v, field_name="label")


class TableConditionalRule(BaseModel):
    """Bounded declarative cell highlight rule for Table columns."""

    model_config = ConfigDict(extra="forbid")

    column: str = Field(min_length=1, max_length=255)
    operator: FilterOperator
    value: Any = None
    values: list[Any] | None = Field(default=None, max_length=25)
    tone: ToneLiteral
    label: str | None = Field(default=None, max_length=80)

    @field_validator("label")
    @classmethod
    def check_safe_rule_label(cls, v: str | None) -> str | None:
        return assert_safe_text(v, field_name="label")


# ---------------------------------------------------------------------------
# Responsive Breakpoint Layout Schemas
# ---------------------------------------------------------------------------


class BreakpointGridConfig(BaseModel):
    """Grid settings for a single responsive viewport breakpoint."""

    model_config = ConfigDict(extra="forbid")

    columns: int = Field(ge=1, le=24)
    row_height: int = Field(default=80, ge=30, le=240)
    allow_overlap: bool = False
    gap_px: int = Field(default=16, ge=0, le=64)


class DashboardBreakpointsConfig(BaseModel):
    """Explicit breakpoint grid definitions (desktop lg, tablet md, mobile sm)."""

    model_config = ConfigDict(extra="forbid")

    lg: BreakpointGridConfig = Field(
        default_factory=lambda: BreakpointGridConfig(columns=12, row_height=80, gap_px=16)
    )
    md: BreakpointGridConfig = Field(
        default_factory=lambda: BreakpointGridConfig(columns=8, row_height=76, gap_px=12)
    )
    sm: BreakpointGridConfig = Field(
        default_factory=lambda: BreakpointGridConfig(columns=1, row_height=72, gap_px=10)
    )

    @model_validator(mode="after")
    def validate_breakpoint_bounds(self) -> DashboardBreakpointsConfig:
        if not (4 <= self.lg.columns <= 24):
            raise ValueError("Desktop 'lg' breakpoint columns must be between 4 and 24.")
        if not (4 <= self.md.columns <= 12):
            raise ValueError("Tablet 'md' breakpoint columns must be between 4 and 12.")
        if not (1 <= self.sm.columns <= 6):
            raise ValueError("Mobile 'sm' breakpoint columns must be between 1 and 6.")
        return self


class BreakpointWidgetPlacement(BaseModel):
    """Explicit grid rectangle and breakpoint visibility override for one widget."""

    model_config = ConfigDict(extra="forbid")

    x: int = Field(ge=0, le=23)
    y: int = Field(ge=0, le=500)
    w: int = Field(ge=1, le=24)
    h: int = Field(ge=1, le=24)
    hidden: bool = False


class WidgetResponsiveLayoutSpec(BaseModel):
    """Optional per-breakpoint overrides stored in widget display_options."""

    model_config = ConfigDict(extra="forbid")

    lg: BreakpointWidgetPlacement | None = None
    md: BreakpointWidgetPlacement | None = None
    sm: BreakpointWidgetPlacement | None = None


class WidgetLayoutPlacementItem(BaseModel):
    """Per-widget placement input used when validating or updating dashboard layouts."""

    model_config = ConfigDict(extra="forbid")

    widget_id: uuid.UUID
    display_order: int = Field(default=0, ge=0, le=1000)
    position_x: int | None = Field(default=None, ge=0, le=23)
    position_y: int | None = Field(default=None, ge=0, le=500)
    width: int | None = Field(default=None, ge=1, le=24)
    height: int | None = Field(default=None, ge=1, le=24)
    is_visible: bool | None = None
    responsive: WidgetResponsiveLayoutSpec | None = None


# ---------------------------------------------------------------------------
# Controlled Theme & Presentation Presets
# ---------------------------------------------------------------------------


class ThemeTokensConfig(BaseModel):
    """Controlled visual design tokens (strictly hex colors & allowlisted enums)."""

    model_config = ConfigDict(extra="forbid")

    background_color: str = "#F8FAFC"
    surface_color: str = "#FFFFFF"
    surface_elevated_color: str = "#F1F5F9"
    text_primary_color: str = "#0F172A"
    text_secondary_color: str = "#475569"
    border_color: str = "#E2E8F0"
    accent_color: str = "#2563EB"
    font_family: FontFamilyLiteral = "system_sans"
    base_font_size: Literal["sm", "md", "lg"] = "md"
    border_radius: Literal["none", "sm", "md", "lg"] = "md"
    spacing_scale: Literal["compact", "comfortable", "relaxed"] = "comfortable"
    chart_palette: list[str] = Field(
        default_factory=lambda: [
            "#2563EB",
            "#0EA5E9",
            "#10B981",
            "#F59E0B",
            "#8B5CF6",
            "#EC4899",
        ],
        min_length=4,
        max_length=12,
    )

    @field_validator(
        "background_color",
        "surface_color",
        "surface_elevated_color",
        "text_primary_color",
        "text_secondary_color",
        "border_color",
        "accent_color",
    )
    @classmethod
    def check_token_hex(cls, v: str, info: Any) -> str:
        res = assert_hex_color(v, field_name=info.field_name)
        assert res is not None
        return res

    @field_validator("chart_palette")
    @classmethod
    def check_palette_hex(cls, items: list[str]) -> list[str]:
        out: list[str] = []
        for idx, item in enumerate(items):
            res = assert_hex_color(item, field_name=f"chart_palette[{idx}]")
            assert res is not None
            out.append(res)
        return out


class ThemeDisplayPreferences(BaseModel):
    """Library-agnostic dashboard chrome & card display preferences."""

    model_config = ConfigDict(extra="forbid")

    show_dashboard_title: bool = True
    show_dashboard_description: bool = True
    show_filter_bar: bool = True
    show_last_updated: bool = True
    show_widget_borders: bool = True
    card_elevation: Literal["flat", "subtle", "raised"] = "subtle"


class DashboardThemeConfig(BaseModel):
    """Validated, schema-versioned dashboard theme & presentation specification."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = Field(default=2, ge=1, le=10)
    preset: Literal["minimal", "professional", "compact", "analytical", "custom"] = "professional"
    mode: Literal["light", "dark", "system"] = "light"
    tokens: ThemeTokensConfig = Field(default_factory=ThemeTokensConfig)
    display_preferences: ThemeDisplayPreferences = Field(default_factory=ThemeDisplayPreferences)

    @model_validator(mode="before")
    @classmethod
    def upgrade_legacy_phase6_theme(cls, raw: Any) -> Any:
        """Accept Phase 6 `{"mode": "neutral"}` / `{}` cleanly without losing validation."""
        if not isinstance(raw, dict):
            return raw
        data = dict(raw)
        if data == {} or (set(data.keys()) == {"mode"} and data.get("mode") == "neutral"):
            return {"schema_version": 2, "preset": "minimal", "mode": "light"}
        if data.get("mode") == "neutral":
            data["mode"] = "light"
        return data


class ThemePresetApplyRequest(BaseModel):
    """Apply or preview one of the built-in deterministic presentation presets."""

    model_config = ConfigDict(extra="forbid")

    preset: ThemePresetLiteral
    mode: Literal["light", "dark", "system"] = "light"
    preview_only: bool = False
    expected_version: int | None = Field(default=None, ge=1)


# ---------------------------------------------------------------------------
# Widget Interactions (Declarative Acyclic Cross-Filtering & Drill-Down)
# ---------------------------------------------------------------------------


class WidgetInteractionTargetSpec(BaseModel):
    """Explicit target widget + dataset/column binding for an interaction."""

    model_config = ConfigDict(extra="forbid")

    target_widget_id: uuid.UUID
    target_dataset_id: uuid.UUID | None = None
    target_column: str | None = Field(default=None, min_length=1, max_length=255)
    filter_operator: Literal[
        "equals",
        "in",
        "greater_than_or_equal",
        "less_than_or_equal",
        "between",
    ] = "equals"
    drill_down_column: str | None = Field(default=None, min_length=1, max_length=255)


class WidgetInteractionSpec(BaseModel):
    """Controlled declarative widget interaction rule (cross-filter, drill-down, or reset)."""

    model_config = ConfigDict(extra="forbid")

    interaction_id: str = Field(
        min_length=1, max_length=64, pattern=r"^[A-Za-z_][A-Za-z0-9_.-]{0,63}$"
    )
    label: str = Field(min_length=1, max_length=120)
    source_widget_id: uuid.UUID
    operation: Literal["filter", "drill_down", "reset"]
    source_field: str | None = Field(default=None, min_length=1, max_length=255)
    targets: list[WidgetInteractionTargetSpec] = Field(default_factory=list, max_length=16)
    max_depth: int = Field(default=2, ge=1, le=5)
    enabled: bool = True

    @field_validator("label")
    @classmethod
    def check_safe_interaction_label(cls, v: str) -> str:
        res = assert_safe_text(v, field_name="label")
        assert res is not None
        return res

    @model_validator(mode="after")
    def validate_operation_requirements(self) -> WidgetInteractionSpec:
        if self.operation == "filter":
            if not self.source_field:
                raise ValueError("Interaction operation 'filter' requires 'source_field'.")
            if not self.targets:
                raise ValueError("Interaction operation 'filter' requires at least one target.")
            for idx, tgt in enumerate(self.targets):
                if not tgt.target_column:
                    raise ValueError(
                        f"Interaction target[{idx}] for 'filter' requires 'target_column'."
                    )
        elif self.operation == "drill_down":
            if not self.source_field:
                raise ValueError("Interaction operation 'drill_down' requires 'source_field'.")
            if not self.targets:
                raise ValueError("Interaction operation 'drill_down' requires at least one target.")
            for idx, tgt in enumerate(self.targets):
                if not tgt.drill_down_column:
                    raise ValueError(
                        f"Interaction target[{idx}] for 'drill_down' requires 'drill_down_column'."
                    )
        return self


class WidgetDisplayOptionsConfig(BaseModel):
    """Strict validated presentation, formatting, responsive layout & interaction options."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = Field(default=2, ge=1, le=10)
    subtitle: str | None = Field(default=None, max_length=200)
    number_format: NumberFormatConfig | None = None
    date_format: DateDisplayFormat | None = None
    null_display: NullDisplayMode = "dash"
    null_label: str | None = Field(default=None, max_length=32)
    empty_state: EmptyStateConfig | None = None
    legend: LegendConfig | None = None
    tooltip: TooltipConfig | None = None
    x_axis: AxisConfig | None = None
    y_axis: AxisConfig | None = None
    color_palette: list[str] | None = Field(default=None, min_length=1, max_length=12)
    accent_color: str | None = None
    loading_placeholder: Literal["skeleton", "spinner", "none"] = "skeleton"
    error_display: Literal["inline_banner", "compact", "hidden"] = "inline_banner"
    responsive: WidgetResponsiveLayoutSpec | None = None
    interactions: list[WidgetInteractionSpec] = Field(default_factory=list, max_length=20)

    @field_validator("subtitle", "null_label")
    @classmethod
    def check_safe_display_strings(cls, v: str | None, info: Any) -> str | None:
        return assert_safe_text(v, field_name=info.field_name)

    @field_validator("accent_color")
    @classmethod
    def check_accent_hex(cls, v: str | None) -> str | None:
        return assert_hex_color(v, field_name="accent_color")

    @field_validator("color_palette")
    @classmethod
    def check_widget_palette_hex(cls, items: list[str] | None) -> list[str] | None:
        if items is None:
            return None
        out: list[str] = []
        for idx, item in enumerate(items):
            res = assert_hex_color(item, field_name=f"color_palette[{idx}]")
            assert res is not None
            out.append(res)
        return out


# ---------------------------------------------------------------------------
# Phase 7 Validation Diagnostics, Requests & Builder Metadata DTOs
# ---------------------------------------------------------------------------


class ValidationIssueItem(BaseModel):
    """Structured validation or compatibility diagnostic returned by customization APIs."""

    error_code: str
    path: str
    message: str
    severity: Literal["ERROR", "WARNING", "INFO"] = "ERROR"
    suggested_correction: str | None = None


class DashboardLayoutUpdateRequest(BaseModel):
    """Validate or atomically persist responsive layout configuration & widget coordinates."""

    model_config = ConfigDict(extra="forbid")

    layout_config: dict[str, Any]
    placements: list[WidgetLayoutPlacementItem] = Field(default_factory=list, max_length=60)
    normalize_responsive: bool = True
    expected_version: int | None = Field(default=None, ge=1)


class DashboardInteractionsUpdateRequest(BaseModel):
    """Atomically validate and replace all declarative widget interactions on a dashboard."""

    model_config = ConfigDict(extra="forbid")

    interactions: list[WidgetInteractionSpec] = Field(default_factory=list, max_length=20)
    expected_version: int | None = Field(default=None, ge=1)


class WidgetInteractionExecuteRequest(BaseModel):
    """Execute a registered widget interaction against compatible target widgets."""

    model_config = ConfigDict(extra="forbid")

    interaction_id: str = Field(min_length=1, max_length=64)
    source_widget_id: uuid.UUID
    selected_value: Any = None
    selected_values: list[Any] | None = Field(default=None, max_length=50)
    depth: int = Field(default=1, ge=1, le=5)
    snapshot: Literal["auto", "draft", "published"] = "auto"


class WidgetInteractionExecuteResponse(BaseModel):
    """Executed target widget data results & applied filter metadata for an interaction."""

    dashboard_id: uuid.UUID
    interaction_id: str
    operation: Literal["filter", "drill_down", "reset"]
    depth: int
    reset_filters: bool = False
    target_results: list[dict[str, Any]] = []
    warnings: list[str] = []


class DashboardWidgetBatchUpdateItem(BaseModel):
    """Atomic widget update element inside PATCH /dashboards/{id}/configuration."""

    model_config = ConfigDict(extra="forbid")

    widget_id: uuid.UUID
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
    data_source: dict[str, Any] | None = None
    configuration: dict[str, Any] | None = None
    display_options: dict[str, Any] | None = None


class DashboardConfigurationPatchRequest(BaseModel):
    """Atomic customization payload updating dashboard settings, theme, layout & widgets."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=2, max_length=150)
    description: str | None = Field(default=None, max_length=1000)
    layout_config: dict[str, Any] | None = None
    theme_config: dict[str, Any] | None = None
    default_filters: list[dict[str, Any]] | None = Field(default=None, max_length=15)
    metadata: dict[str, Any] | None = None
    widget_updates: list[DashboardWidgetBatchUpdateItem] = Field(
        default_factory=list, max_length=24
    )
    interactions: list[WidgetInteractionSpec] | None = Field(default=None, max_length=20)
    change_summary: str = Field(
        default="Customized dashboard configuration", min_length=1, max_length=255
    )
    expected_version: int | None = Field(default=None, ge=1)


class DashboardConfigurationValidationResponse(BaseModel):
    """Structured result from POST /dashboards/{id}/configuration/validate."""

    valid: bool
    dashboard_id: uuid.UUID
    config_schema_version: int
    errors: list[ValidationIssueItem] = []
    warnings: list[ValidationIssueItem] = []
    layout_validation: dict[str, Any] | None = None
    filter_compatibility: list[dict[str, Any]] = []
    interaction_validation: dict[str, Any] | None = None


class DashboardFilterValidationResponse(BaseModel):
    """Filter mapping & widget compatibility diagnostics without persistence."""

    valid: bool
    errors: list[ValidationIssueItem] = []
    warnings: list[ValidationIssueItem] = []
    filters: list[dict[str, Any]] = []


class WidgetTypeMetadataItem(BaseModel):
    """Schema & capability summary for a supported widget or chart type."""

    key: str
    widget_type: WidgetType
    chart_type: ChartType | None = None
    display_name: str
    description: str
    size_bounds: dict[str, int]
    supported_display_options: list[str]
    required_field_roles: dict[str, str]
    default_configuration: dict[str, Any]
    default_display_options: dict[str, Any]
    configuration_json_schema: dict[str, Any] | None = None


class DatasetFieldCapabilityItem(BaseModel):
    """Schema-aware column capability entry exposed by the dashboard builder."""

    column_name: str
    inferred_type: str
    storage_type: str
    is_identifier_like: bool
    analytical_role: str
    non_null_count: int
    distinct_count: int
    missing_percentage: float
    flags: list[str] = []
    eligible_roles: list[
        Literal["measure", "dimension", "temporal", "boolean", "filter", "table_column"]
    ]
    supported_aggregations: list[AggregationFunction]
    supported_filter_operators: list[FilterOperator]


class DashboardFieldsResponse(BaseModel):
    """Schema-aware dataset version field capabilities for dashboard widget binding."""

    project_id: uuid.UUID
    dataset_id: uuid.UUID
    dataset_version_id: uuid.UUID
    cleaning_run_id: uuid.UUID | None = None
    source_kind: Literal["dataset_version", "cleaning_run"]
    source_checksum_sha256: str
    total_rows: int
    fields: list[DatasetFieldCapabilityItem]
    eligible_measures: list[str]
    eligible_dimensions: list[str]
    eligible_temporal_fields: list[str]
    identifier_columns: list[str]
    warnings: list[str] = []
