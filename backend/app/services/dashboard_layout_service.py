"""Library-agnostic 12-column responsive grid validation and auto-packing layout engine."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.core.exceptions import ValidationError
from app.models.enums import ChartType, WidgetType
from app.schemas.dashboard import LayoutGridConfig
from app.schemas.dashboard_customization import (
    BreakpointGridConfig,
    DashboardBreakpointsConfig,
)

_SIZE_BOUNDS: dict[WidgetType, tuple[int, int, int, int]] = {
    # (min_w, max_w, min_h, max_h)
    WidgetType.KPI: (2, 12, 2, 6),
    WidgetType.TEXT: (3, 12, 2, 10),
    WidgetType.QUALITY: (4, 12, 3, 12),
    WidgetType.TABLE: (6, 12, 4, 16),
    WidgetType.CHART: (4, 12, 3, 16),
}


@dataclass(slots=True)
class LayoutBox:
    """Grid rectangle occupied by a dashboard widget."""

    key: str
    widget_type: WidgetType
    chart_type: ChartType | None
    position_x: int
    position_y: int
    width: int
    height: int
    display_order: int
    is_visible: bool = True


def compute_responsive_layout(
    box: LayoutBox, *, desktop_columns: int = 12
) -> dict[str, dict[str, int]]:
    """Derive deterministic breakpoint placements from desktop grid coordinates."""
    tablet_cols = max(4, min(8, desktop_columns // 2 + (desktop_columns % 2)))
    md_w = min(tablet_cols, max(2, round(box.width * tablet_cols / desktop_columns)))
    return {
        "lg": {
            "columns": desktop_columns,
            "x": box.position_x,
            "y": box.position_y,
            "w": box.width,
            "h": box.height,
        },
        "md": {
            "columns": tablet_cols,
            "w": md_w,
            "h": box.height,
        },
        "sm": {
            "columns": 1,
            "w": 1,
            "h": box.height,
        },
    }


def validate_layout_boxes(
    boxes: list[LayoutBox],
    *,
    grid_columns: int = 12,
    allow_overlap: bool = False,
) -> dict[str, Any]:
    """Validate grid coordinates, min/max dimensions, and optional non-overlap."""
    visible_boxes: list[LayoutBox] = []
    for box in boxes:
        min_w, max_w, min_h, max_h = _SIZE_BOUNDS[box.widget_type]
        eff_max_w = min(max_w, grid_columns)
        if box.position_x < 0 or box.position_y < 0:
            raise ValidationError(
                f"Widget '{box.key}' cannot have negative grid coordinates.",
                details={"code": "INVALID_LAYOUT_COORDINATES", "widget": box.key},
            )
        if box.width < min_w or box.width > eff_max_w:
            raise ValidationError(
                f"Widget '{box.key}' width {box.width} must be between {min_w} and {eff_max_w}.",
                details={"code": "INVALID_LAYOUT_DIMENSIONS", "widget": box.key},
            )
        if box.height < min_h or box.height > max_h:
            raise ValidationError(
                f"Widget '{box.key}' height {box.height} must be between {min_h} and {max_h}.",
                details={"code": "INVALID_LAYOUT_DIMENSIONS", "widget": box.key},
            )
        if box.position_x + box.width > grid_columns:
            raise ValidationError(
                f"Widget '{box.key}' overflows {grid_columns}-column grid "
                f"(x={box.position_x} + width={box.width}).",
                details={"code": "LAYOUT_OUT_OF_BOUNDS", "widget": box.key},
            )
        if box.is_visible:
            visible_boxes.append(box)

    overlaps: list[tuple[str, str]] = []
    for i in range(len(visible_boxes)):
        a = visible_boxes[i]
        for j in range(i + 1, len(visible_boxes)):
            b = visible_boxes[j]
            x_overlap = a.position_x < (b.position_x + b.width) and b.position_x < (
                a.position_x + a.width
            )
            y_overlap = a.position_y < (b.position_y + b.height) and b.position_y < (
                a.position_y + a.height
            )
            if x_overlap and y_overlap:
                overlaps.append((a.key, b.key))

    if overlaps and not allow_overlap:
        first, second = overlaps[0]
        raise ValidationError(
            f"Dashboard layout overlap detected between widgets '{first}' and '{second}'.",
            details={
                "code": "LAYOUT_OVERLAP_CONFLICT",
                "overlapping_pairs": overlaps,
            },
        )

    max_y = max((b.position_y + b.height for b in visible_boxes), default=0)
    return {
        "valid": True,
        "grid_columns": grid_columns,
        "allow_overlap": allow_overlap,
        "visible_widget_count": len(visible_boxes),
        "total_grid_rows": max_y,
        "overlapping_pairs": overlaps,
    }


def _effective_min_width(min_w: int, bp_cols: int) -> int:
    """Scale widget minimum grid spans proportionally on narrower tablet/mobile breakpoints."""
    if bp_cols == 1:
        return 1
    if bp_cols >= 12:
        return min_w
    return max(2, min(bp_cols, round(min_w * bp_cols / 12)))


def _pack_for_breakpoint(
    boxes: list[LayoutBox],
    *,
    bp_cols: int,
    desktop_cols: int,
) -> dict[str, dict[str, Any]]:
    """Deterministically pack or adapt widget placements onto a target breakpoint width."""
    ordered = sorted(boxes, key=lambda b: (b.display_order, b.position_y, b.position_x, b.key))
    cur_x = 0
    cur_y = 0
    row_max_h = 0
    packed: dict[str, dict[str, Any]] = {}

    for box in ordered:
        min_w, _max_w, min_h, max_h = _SIZE_BOUNDS[box.widget_type]
        eff_min_w = _effective_min_width(min_w, bp_cols)
        scaled_w = max(eff_min_w, round(box.width * bp_cols / max(1, desktop_cols)))
        w = max(1, min(bp_cols, scaled_w))
        h = max(min_h, min(max_h, box.height))

        if not box.is_visible:
            packed[box.key] = {"x": 0, "y": 0, "w": w, "h": h, "hidden": True}
            continue

        if cur_x + w > bp_cols:
            cur_x = 0
            cur_y += row_max_h
            row_max_h = 0

        packed[box.key] = {"x": cur_x, "y": cur_y, "w": w, "h": h, "hidden": False}
        cur_x += w
        row_max_h = max(row_max_h, h)
        if cur_x >= bp_cols:
            cur_x = 0
            cur_y += row_max_h
            row_max_h = 0

    return packed


def _validate_single_breakpoint(
    *,
    bp_name: str,
    bp_cfg: BreakpointGridConfig,
    boxes: list[LayoutBox],
    explicit_placements: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Validate bounds, adapted min/max dimensions, and non-overlap for one breakpoint."""
    bp_cols = bp_cfg.columns
    visible_rects: list[tuple[str, int, int, int, int]] = []
    out_map: dict[str, dict[str, Any]] = {}

    for box in boxes:
        min_w, max_w, min_h, max_h = _SIZE_BOUNDS[box.widget_type]
        eff_min_w = _effective_min_width(min_w, bp_cols)
        eff_max_w = min(max_w, bp_cols)
        pl = explicit_placements[box.key]
        px = int(pl["x"])
        py = int(pl["y"])
        pw = int(pl["w"])
        ph = int(pl["h"])
        hidden = bool(pl.get("hidden", not box.is_visible))

        if px < 0 or py < 0:
            raise ValidationError(
                f"Widget '{box.key}' breakpoint '{bp_name}' cannot have negative coordinates.",
                details={
                    "code": "INVALID_RESPONSIVE_LAYOUT",
                    "breakpoint": bp_name,
                    "widget": box.key,
                },
            )
        if pw < eff_min_w or pw > eff_max_w:
            raise ValidationError(
                f"Widget '{box.key}' breakpoint '{bp_name}' width {pw} must be between "
                f"{eff_min_w} and {eff_max_w}.",
                details={
                    "code": "INVALID_RESPONSIVE_LAYOUT",
                    "breakpoint": bp_name,
                    "widget": box.key,
                },
            )
        if ph < min_h or ph > max_h:
            raise ValidationError(
                f"Widget '{box.key}' breakpoint '{bp_name}' height {ph} must be between "
                f"{min_h} and {max_h}.",
                details={
                    "code": "INVALID_RESPONSIVE_LAYOUT",
                    "breakpoint": bp_name,
                    "widget": box.key,
                },
            )
        if px + pw > bp_cols:
            raise ValidationError(
                f"Widget '{box.key}' overflows {bp_cols}-column '{bp_name}' grid "
                f"(x={px} + w={pw}).",
                details={
                    "code": "INVALID_RESPONSIVE_LAYOUT",
                    "breakpoint": bp_name,
                    "widget": box.key,
                },
            )
        out_map[box.key] = {
            "columns": bp_cols,
            "x": px,
            "y": py,
            "w": pw,
            "h": ph,
            "hidden": hidden,
        }
        if not hidden and box.is_visible:
            visible_rects.append((box.key, px, py, pw, ph))

    overlaps: list[tuple[str, str]] = []
    for i in range(len(visible_rects)):
        k1, x1, y1, w1, h1 = visible_rects[i]
        for j in range(i + 1, len(visible_rects)):
            k2, x2, y2, w2, h2 = visible_rects[j]
            if (x1 < x2 + w2 and x2 < x1 + w1) and (y1 < y2 + h2 and y2 < y1 + h1):
                overlaps.append((k1, k2))

    if overlaps and not bp_cfg.allow_overlap:
        first, second = overlaps[0]
        raise ValidationError(
            f"Responsive '{bp_name}' layout overlap between widgets '{first}' and '{second}'.",
            details={
                "code": "INVALID_RESPONSIVE_LAYOUT",
                "breakpoint": bp_name,
                "overlapping_pairs": overlaps,
            },
        )

    return {
        "valid": True,
        "columns": bp_cols,
        "allow_overlap": bp_cfg.allow_overlap,
        "visible_widget_count": len(visible_rects),
        "total_grid_rows": max((y + h for _, _, y, _, h in visible_rects), default=0),
        "overlapping_pairs": overlaps,
        "placements": out_map,
    }


def validate_responsive_layout(
    boxes: list[LayoutBox],
    layout_config: LayoutGridConfig | dict[str, Any] | None,
    *,
    per_widget_overrides: dict[str, dict[str, Any]] | None = None,
    normalize_missing: bool = True,
) -> dict[str, Any]:
    """Validate lg, md, and sm responsive grids independently with collision detection."""
    grid_cfg = (
        layout_config
        if isinstance(layout_config, LayoutGridConfig)
        else LayoutGridConfig.model_validate(layout_config or {})
    )
    breakpoints: DashboardBreakpointsConfig = grid_cfg.breakpoints  # type: ignore[assignment]
    overrides_by_key = per_widget_overrides or {}

    # Canonical lg check preserves Phase 6 strict validation codes as well
    lg_raw: dict[str, dict[str, Any]] = {}
    lg_boxes: list[LayoutBox] = []
    for box in boxes:
        w_ov = overrides_by_key.get(box.key, {})
        lg_ov = w_ov.get("lg")
        if lg_ov:
            eff_box = LayoutBox(
                key=box.key,
                widget_type=box.widget_type,
                chart_type=box.chart_type,
                position_x=int(lg_ov["x"]),
                position_y=int(lg_ov["y"]),
                width=int(lg_ov["w"]),
                height=int(lg_ov["h"]),
                display_order=box.display_order,
                is_visible=box.is_visible and not bool(lg_ov.get("hidden", False)),
            )
            lg_raw[box.key] = {
                "x": eff_box.position_x,
                "y": eff_box.position_y,
                "w": eff_box.width,
                "h": eff_box.height,
                "hidden": not eff_box.is_visible,
            }
            lg_boxes.append(eff_box)
        else:
            lg_raw[box.key] = {
                "x": box.position_x,
                "y": box.position_y,
                "w": box.width,
                "h": box.height,
                "hidden": not box.is_visible,
            }
            lg_boxes.append(box)

    validate_layout_boxes(
        lg_boxes,
        grid_columns=breakpoints.lg.columns,
        allow_overlap=breakpoints.lg.allow_overlap,
    )
    lg_res = _validate_single_breakpoint(
        bp_name="lg",
        bp_cfg=breakpoints.lg,
        boxes=lg_boxes,
        explicit_placements=lg_raw,
    )

    packed_md = (
        _pack_for_breakpoint(
            lg_boxes,
            bp_cols=breakpoints.md.columns,
            desktop_cols=breakpoints.lg.columns,
        )
        if normalize_missing
        else {}
    )
    packed_sm = (
        _pack_for_breakpoint(
            lg_boxes,
            bp_cols=breakpoints.sm.columns,
            desktop_cols=breakpoints.lg.columns,
        )
        if normalize_missing
        else {}
    )

    md_raw: dict[str, dict[str, Any]] = {}
    sm_raw: dict[str, dict[str, Any]] = {}
    for box in lg_boxes:
        w_ov = overrides_by_key.get(box.key, {})
        if w_ov.get("md"):
            md_raw[box.key] = dict(w_ov["md"])
        elif box.key in packed_md:
            md_raw[box.key] = packed_md[box.key]
        else:
            fallback = compute_responsive_layout(box, desktop_columns=breakpoints.lg.columns)["md"]
            md_raw[box.key] = {
                "x": 0,
                "y": box.display_order * fallback["h"],
                "w": min(breakpoints.md.columns, fallback["w"]),
                "h": fallback["h"],
                "hidden": not box.is_visible,
            }

        if w_ov.get("sm"):
            sm_raw[box.key] = dict(w_ov["sm"])
        elif box.key in packed_sm:
            sm_raw[box.key] = packed_sm[box.key]
        else:
            fallback_sm = compute_responsive_layout(box, desktop_columns=breakpoints.lg.columns)[
                "sm"
            ]
            sm_raw[box.key] = {
                "x": 0,
                "y": box.display_order * fallback_sm["h"],
                "w": min(breakpoints.sm.columns, fallback_sm["w"]),
                "h": fallback_sm["h"],
                "hidden": not box.is_visible,
            }

    md_res = _validate_single_breakpoint(
        bp_name="md",
        bp_cfg=breakpoints.md,
        boxes=lg_boxes,
        explicit_placements=md_raw,
    )
    sm_res = _validate_single_breakpoint(
        bp_name="sm",
        bp_cfg=breakpoints.sm,
        boxes=lg_boxes,
        explicit_placements=sm_raw,
    )

    per_widget_normalized: dict[str, dict[str, Any]] = {}
    for box in lg_boxes:
        per_widget_normalized[box.key] = {
            "lg": lg_res["placements"][box.key],
            "md": md_res["placements"][box.key],
            "sm": sm_res["placements"][box.key],
        }

    return {
        "valid": True,
        "grid_columns": breakpoints.lg.columns,
        "allow_overlap": breakpoints.lg.allow_overlap,
        "visible_widget_count": lg_res["visible_widget_count"],
        "total_grid_rows": lg_res["total_grid_rows"],
        "overlapping_pairs": lg_res["overlapping_pairs"],
        "breakpoints": {
            "lg": {k: v for k, v in lg_res.items() if k != "placements"},
            "md": {k: v for k, v in md_res.items() if k != "placements"},
            "sm": {k: v for k, v in sm_res.items() if k != "placements"},
        },
        "normalized_placements": per_widget_normalized,
    }


def auto_pack_grid_boxes(
    desired_sizes: list[tuple[WidgetType, ChartType | None, int, int]],
    *,
    grid_columns: int = 12,
) -> list[tuple[int, int, int, int, int]]:
    """Deterministically pack widgets left-to-right across a `grid_columns` grid without overlap.

    Returns list of (position_x, position_y, width, height, display_order).
    """
    placements: list[tuple[int, int, int, int, int]] = []
    cur_x = 0
    cur_y = 0
    row_max_h = 0

    for idx, (w_type, _c_type, raw_w, raw_h) in enumerate(desired_sizes):
        min_w, max_w, min_h, max_h = _SIZE_BOUNDS[w_type]
        w = max(min_w, min(max_w, grid_columns, raw_w))
        h = max(min_h, min(max_h, raw_h))

        if cur_x + w > grid_columns:
            cur_x = 0
            cur_y += row_max_h
            row_max_h = 0

        placements.append((cur_x, cur_y, w, h, idx))
        cur_x += w
        row_max_h = max(row_max_h, h)

        if cur_x >= grid_columns:
            cur_x = 0
            cur_y += row_max_h
            row_max_h = 0

    return placements
