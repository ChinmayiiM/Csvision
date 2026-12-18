"""Unit tests for Phase 7 widget customization, themes, bounds & responsive layouts."""

from __future__ import annotations

import pytest
from app.core.config import Settings
from app.core.exceptions import ValidationError
from app.models.enums import ChartType, WidgetType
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
from app.schemas.dashboard_customization import DashboardThemeConfig
from app.services.dashboard_layout_service import LayoutBox, validate_responsive_layout
from app.services.dashboard_theme_service import (
    build_theme_from_preset,
    list_theme_presets,
    validate_and_normalize_theme,
)
from app.services.widget_validation_service import validate_widget_display_options


def test_widget_schemas_and_display_compatibility_across_all_types() -> None:
    settings = Settings(APP_ENV="test", DEV_IDENTITY_ENABLED=True)

    # 1. KPI with thresholds & comparison polarity
    kpi = KPIWidgetConfig.model_validate(
        {
            "metric": {"column": "val", "function": "SUM"},
            "comparison": {
                "mode": "fixed_target",
                "target_value": 100.0,
                "label": "Target Goal",
                "trend_polarity": "lower_is_better",
            },
            "conditional_thresholds": [
                {"operator": "gte", "value": 100.0, "tone": "positive", "label": "Met"},
                {"operator": "between", "values": [50.0, 99.0], "tone": "warning"},
            ],
        }
    )
    assert kpi.schema_version == 2
    assert len(kpi.conditional_thresholds) == 2

    # 2. Table config checks duplicate columns, hidden-all rejection & unknown option keys
    tbl = TableWidgetConfig.model_validate(
        {
            "columns": ["a", "b"],
            "show_row_numbers": True,
            "column_options": {
                "a": {"label": "Col A", "visible": True, "align": "right"},
                "b": {"visible": False},
            },
        }
    )
    assert tbl.show_row_numbers is True
    with pytest.raises(ValueError):
        TableWidgetConfig.model_validate(
            {
                "columns": ["a"],
                "column_options": {"a": {"visible": False}},
            }
        )
    with pytest.raises(ValueError):
        TableWidgetConfig.model_validate(
            {
                "columns": ["a"],
                "column_options": {"missing_col": {"visible": True}},
            }
        )

    # 3. Bar, Line/Area, Pie/Donut, Histogram, Scatter, Heatmap, Quality, Text validations
    bar_ok = BarChartConfig.model_validate(
        {
            "variant": "stacked",
            "dimension_column": "cat",
            "series_column": "sub",
            "measures": [{"column": "m", "function": "SUM"}],
            "normalize_stacked_percentage": True,
        }
    )
    assert bar_ok.normalize_stacked_percentage is True
    with pytest.raises(ValueError):
        BarChartConfig.model_validate(
            {
                "variant": "vertical",
                "dimension_column": "cat",
                "measures": [{"column": "m", "function": "SUM"}],
                "normalize_stacked_percentage": True,
            }
        )

    # Category-mode line chart must reject temporal granularity / missing_periods
    with pytest.raises(ValueError):
        LineAreaChartConfig.model_validate(
            {
                "mode": "category",
                "dimension_column": "cat",
                "granularity": "month",
                "measures": [{"function": "COUNT"}],
            }
        )
    cat_line = LineAreaChartConfig.model_validate(
        {
            "mode": "category",
            "dimension_column": "cat",
            "measures": [{"function": "COUNT"}],
            "category_order": "label_asc",
        }
    )
    assert cat_line.granularity is None

    # Text rejects <script>, HTML iframe, CSS expression & template expressions
    with pytest.raises(ValueError):
        TextInsightWidgetConfig.model_validate({"content": "<script>alert(1)</script>"})
    with pytest.raises(ValueError):
        TextInsightWidgetConfig.model_validate({"content": "Total = {{sum(x)}}"})
    assert (
        TextInsightWidgetConfig.model_validate({"content": "Clean observation"}).schema_version == 2
    )

    # Unknown configuration key rejected cleanly (extra="forbid")
    with pytest.raises(ValueError):
        HistogramChartConfig.model_validate({"column": "m", "bins": 5, "unknown_flag": True})
    assert ScatterChartConfig.model_validate({"x_column": "a", "y_column": "b"}).point_radius == 4
    assert (
        HeatmapChartConfig.model_validate(
            {"mode": "correlation_matrix", "columns": ["a", "b"]}
        ).color_scale
        == "diverging"
    )
    assert (
        PieDonutChartConfig.model_validate(
            {"dimension_column": "cat", "measure": {"function": "COUNT"}}
        ).other_label
        == "Other"
    )
    assert QualityWidgetConfig.model_validate({"max_issues": 5}).include_remediation_hints is True

    # Display options compatibility per widget type
    with pytest.raises(ValidationError):
        validate_widget_display_options(
            widget_type=WidgetType.KPI,
            chart_type=None,
            normalized_cfg=kpi.model_dump(mode="json"),
            raw_display_options={"x_axis": {"label": "Invalid"}},
            settings=settings,
        )
    with pytest.raises(ValidationError):
        validate_widget_display_options(
            widget_type=WidgetType.CHART,
            chart_type=ChartType.PIE,
            normalized_cfg={},
            raw_display_options={"y_axis": {"label": "No Y Axis"}},
            settings=settings,
        )
    with pytest.raises(ValidationError):
        validate_widget_display_options(
            widget_type=WidgetType.CHART,
            chart_type=ChartType.SCATTER,
            normalized_cfg={},
            raw_display_options={"date_format": "iso"},
            settings=settings,
        )
    with pytest.raises(ValidationError):
        validate_widget_display_options(
            widget_type=WidgetType.TEXT,
            chart_type=None,
            normalized_cfg={"content": "Just text", "summary_bindings": []},
            raw_display_options={"number_format": {"mode": "compact"}},
            settings=settings,
        )


def test_theme_presets_legacy_upgrade_and_security_bounds() -> None:
    settings = Settings(
        APP_ENV="test",
        DEV_IDENTITY_ENABLED=True,
        DASHBOARD_MAX_CONFIG_DEPTH=4,
        DASHBOARD_MAX_CONFIG_BYTES=4096,
    )

    presets = list_theme_presets()
    assert [p["id"] for p in presets] == ["minimal", "professional", "compact", "analytical"]

    for key in ("minimal", "professional", "compact", "analytical"):
        light = build_theme_from_preset(key, mode="light")
        dark = build_theme_from_preset(key, mode="dark")
        assert light["mode"] == "light"
        assert dark["mode"] == "dark"
        assert light["tokens"]["background_color"] != dark["tokens"]["background_color"]

    # Legacy Phase 6 {"mode": "neutral"} upgrades gracefully
    legacy = validate_and_normalize_theme({"mode": "neutral"}, settings)
    parsed_legacy = DashboardThemeConfig.model_validate(legacy)
    assert parsed_legacy.mode == "light"
    assert parsed_legacy.preset == "minimal"

    # Arbitrary CSS / invalid hex / unknown keys / excessive depth rejected
    with pytest.raises(ValidationError) as exc_css:
        validate_and_normalize_theme(
            {"tokens": {"accent_color": "red; background:url(javascript:alert(1))"}},
            settings,
        )
    assert exc_css.value.details["code"] == "INVALID_THEME_CONFIGURATION"

    with pytest.raises(ValidationError):
        validate_and_normalize_theme({"tokens": {"font_family": "Comic Sans MS"}}, settings)

    with pytest.raises(ValidationError):
        validate_and_normalize_theme({"arbitrary_injected_prop": True}, settings)

    with pytest.raises(ValidationError):
        validate_and_normalize_theme({"a": {"b": {"c": {"d": {"e": 1}}}}}, settings)


def test_responsive_layout_validation_across_lg_md_and_sm_breakpoints() -> None:
    boxes = [
        LayoutBox("w1", WidgetType.KPI, None, 0, 0, 6, 2, 0, is_visible=True),
        LayoutBox("w2", WidgetType.CHART, ChartType.BAR, 6, 0, 6, 4, 1, is_visible=True),
        LayoutBox("w3", WidgetType.TABLE, None, 0, 4, 12, 4, 2, is_visible=True),
    ]
    layout_cfg = {
        "breakpoints": {
            "lg": {"columns": 12, "row_height": 80, "allow_overlap": False, "gap_px": 16},
            "md": {"columns": 8, "row_height": 76, "allow_overlap": False, "gap_px": 12},
            "sm": {"columns": 4, "row_height": 72, "allow_overlap": False, "gap_px": 10},
        }
    }

    # Auto-normalized md & sm pass without collision
    res_auto = validate_responsive_layout(boxes, layout_cfg, normalize_missing=True)
    assert res_auto["valid"] is True
    assert res_auto["breakpoints"]["md"]["columns"] == 8
    assert res_auto["breakpoints"]["sm"]["columns"] == 4
    assert res_auto["normalized_placements"]["w3"]["sm"]["w"] == 4

    # Explicit md out-of-bounds width (x=6 + w=4 > 8) rejected
    with pytest.raises(ValidationError) as exc_oob:
        validate_responsive_layout(
            boxes,
            layout_cfg,
            per_widget_overrides={"w2": {"md": {"x": 6, "y": 0, "w": 4, "h": 4}}},
        )
    assert exc_oob.value.details["code"] == "INVALID_RESPONSIVE_LAYOUT"

    # Explicit sm overlap between w1 & w2 rejected when neither is hidden
    with pytest.raises(ValidationError) as exc_ov:
        validate_responsive_layout(
            boxes,
            layout_cfg,
            per_widget_overrides={
                "w1": {"sm": {"x": 0, "y": 0, "w": 4, "h": 2}},
                "w2": {"sm": {"x": 0, "y": 1, "w": 4, "h": 4}},
            },
        )
    assert exc_ov.value.details["code"] == "INVALID_RESPONSIVE_LAYOUT"

    # Hiding w2 at sm avoids collision cleanly
    res_hidden = validate_responsive_layout(
        boxes,
        layout_cfg,
        per_widget_overrides={
            "w1": {"sm": {"x": 0, "y": 0, "w": 4, "h": 2, "hidden": False}},
            "w2": {"sm": {"x": 0, "y": 1, "w": 4, "h": 4, "hidden": True}},
        },
    )
    assert res_hidden["breakpoints"]["sm"]["visible_widget_count"] == 2
