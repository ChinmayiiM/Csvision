"""Unit tests for Phase 6 12-column layout validation, auto-packing, and widget configs."""

from __future__ import annotations

import pytest
from app.core.exceptions import ValidationError
from app.models.enums import ChartType, WidgetType
from app.services.dashboard_layout_service import (
    LayoutBox,
    auto_pack_grid_boxes,
    compute_responsive_layout,
    validate_layout_boxes,
)


def test_layout_validation_rejects_negative_overflow_dimensions_and_overlaps() -> None:
    # Negative coordinate rejected
    with pytest.raises(ValidationError):
        validate_layout_boxes(
            [LayoutBox("w1", WidgetType.KPI, None, -1, 0, 3, 2, 0)],
            grid_columns=12,
        )

    # Minimum width / height enforced (Table min_w=6, min_h=4)
    with pytest.raises(ValidationError):
        validate_layout_boxes(
            [LayoutBox("tbl", WidgetType.TABLE, None, 0, 0, 4, 4, 0)],
            grid_columns=12,
        )

    # Grid width overflow rejected
    with pytest.raises(ValidationError):
        validate_layout_boxes(
            [LayoutBox("chart", WidgetType.CHART, ChartType.BAR, 8, 0, 6, 4, 0)],
            grid_columns=12,
        )

    # Overlap blocked when allow_overlap=False
    overlapping = [
        LayoutBox("w1", WidgetType.CHART, ChartType.BAR, 0, 0, 6, 4, 0),
        LayoutBox("w2", WidgetType.CHART, ChartType.LINE, 4, 2, 6, 4, 1),
    ]
    with pytest.raises(ValidationError) as exc_info:
        validate_layout_boxes(overlapping, grid_columns=12, allow_overlap=False)
    assert exc_info.value.details["code"] == "LAYOUT_OVERLAP_CONFLICT"

    # Explicit opt-in allow_overlap=True permits overlap
    res_allowed = validate_layout_boxes(overlapping, grid_columns=12, allow_overlap=True)
    assert res_allowed["valid"] is True
    assert len(res_allowed["overlapping_pairs"]) == 1

    # Hidden widgets do not trigger overlap failures
    hidden_overlap = [
        LayoutBox("w1", WidgetType.CHART, ChartType.BAR, 0, 0, 6, 4, 0, is_visible=True),
        LayoutBox("w2", WidgetType.CHART, ChartType.LINE, 4, 2, 6, 4, 1, is_visible=False),
    ]
    res_hidden = validate_layout_boxes(hidden_overlap, grid_columns=12, allow_overlap=False)
    assert res_hidden["visible_widget_count"] == 1


def test_auto_pack_grid_and_responsive_breakpoints_produce_valid_non_overlapping_grid() -> None:
    specs = [
        (WidgetType.KPI, None, 3, 2),
        (WidgetType.KPI, None, 3, 2),
        (WidgetType.KPI, None, 3, 2),
        (WidgetType.KPI, None, 3, 2),
        (WidgetType.CHART, ChartType.LINE, 6, 4),
        (WidgetType.CHART, ChartType.BAR, 6, 4),
        (WidgetType.TABLE, None, 12, 5),
    ]
    packed = auto_pack_grid_boxes(specs, grid_columns=12)
    boxes = [
        LayoutBox(f"w{idx}", specs[idx][0], specs[idx][1], px, py, pw, ph, order)
        for idx, (px, py, pw, ph, order) in enumerate(packed)
    ]
    result = validate_layout_boxes(boxes, grid_columns=12, allow_overlap=False)
    assert result["valid"] is True
    assert result["total_grid_rows"] == 11
    resp = compute_responsive_layout(boxes[4], desktop_columns=12)
    assert resp["lg"]["w"] == 6
    assert resp["sm"]["columns"] == 1
