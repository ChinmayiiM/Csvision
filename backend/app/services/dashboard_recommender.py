"""Domain-agnostic automatic dashboard widget recommendation & layout synthesis."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.enums import ChartType, WidgetType
from app.repositories.profiling_repository import ProfilingRepository
from app.schemas.analytics import RelationshipDiscoveryRequest
from app.schemas.dashboard import (
    DashboardRecommendRequest,
    LayoutGridConfig,
    WidgetSourceSpec,
)
from app.services.analytics_source import inspect_parquet_descriptors, resolve_analytical_source
from app.services.dashboard_layout_service import auto_pack_grid_boxes
from app.services.permission_service import ActorIdentity, ProjectPermission
from app.services.relationship_service import classify_columns, run_relationship_discovery
from app.storage.base import StorageBackend
from app.utils.duckdb_helpers import duckdb_connection, materialized_storage_file

_ALL_SECTIONS = (
    "overview",
    "kpis",
    "quality",
    "trends",
    "breakdowns",
    "comparisons",
    "distributions",
    "correlations",
)


def recommend_dashboard_widgets(
    db: Session,
    actor: ActorIdentity,
    settings: Settings,
    storage: StorageBackend,
    *,
    project_id: uuid.UUID,
    request: DashboardRecommendRequest,
    layout_config: LayoutGridConfig | None = None,
) -> dict[str, Any]:
    """Recommend non-redundant, schema-grounded widgets positioned cleanly on a 12-col grid."""
    grid_cfg = layout_config or LayoutGridConfig(columns=settings.DASHBOARD_GRID_COLUMNS)
    max_widgets = min(request.max_widgets, settings.DASHBOARD_MAX_RECOMMENDATIONS)

    source = resolve_analytical_source(
        db,
        actor,
        storage,
        dataset_id=request.dataset_id,
        version_id=request.dataset_version_id,
        cleaning_run_id=request.cleaning_run_id,
        permission=ProjectPermission.CREATE_CUSTOMIZE_DASHBOARD,
    )
    if source.project_id != project_id:
        from app.core.exceptions import ForbiddenError

        raise ForbiddenError("Source dataset does not belong to the requested project.")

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

    with (
        materialized_storage_file(storage, source.storage_key, settings.CSV_TEMP_DIR) as pq_path,
        duckdb_connection(settings.CSV_TEMP_DIR) as conn,
    ):
        descriptors, by_name = inspect_parquet_descriptors(conn, pq_path, source.schema_columns_raw)
        total_rows, _classified, grouped, base_warnings = classify_columns(
            conn, pq_path, descriptors, profile, settings
        )
        rel_summary = (
            run_relationship_discovery(
                conn,
                pq_path,
                descriptors,
                by_name,
                RelationshipDiscoveryRequest(max_relationships=12),
                settings,
            )
            if total_rows > 0
            else {"relationships": []}
        )

    warnings = list(base_warnings)
    if source.dataset.status.value == "archived":
        warnings.append("Source dataset is archived; new dashboard generation is restricted.")

    if total_rows == 0 or not descriptors:
        warnings.append(
            "Dataset source contains zero populated rows; no analytical widgets recommended."
        )
        return {
            "project_id": project_id,
            "dataset_id": source.dataset.id,
            "dataset_version_id": source.version.id,
            "cleaning_run_id": source.cleaning_run.id if source.cleaning_run else None,
            "source_kind": source.source_kind,
            "source_checksum_sha256": source.source_checksum_sha256,
            "can_generate": False,
            "sections_available": [],
            "layout_config": grid_cfg.model_dump(mode="json"),
            "recommendations": [],
            "warnings": warnings,
        }

    preferred = (
        {s.strip().lower() for s in request.preferred_sections if s.strip()}
        if request.preferred_sections
        else set(_ALL_SECTIONS)
    )

    num_cols = [c["column_name"] for c in grouped["numeric_measures"]]
    cat_entries = grouped["categorical_dimensions"] + grouped["boolean_columns"]
    temp_cols = [c["column_name"] for c in grouped["temporal_dimensions"]]
    id_cols = [c["column_name"] for c in grouped["identifier_columns"]]

    filterable_cols = [c["column_name"] for c in cat_entries[:4]] + temp_cols[:2] + num_cols[:2]
    filterable_cols = list(dict.fromkeys(filterable_cols))[:10]
    widget_source = WidgetSourceSpec(
        dataset_id=source.dataset.id,
        dataset_version_id=source.version.id,
        cleaning_run_id=source.cleaning_run.id if source.cleaning_run else None,
        allowed_filter_columns=filterable_cols,
    )

    candidates: list[dict[str, Any]] = []
    sections_available: list[str] = []
    seen_signatures: set[tuple[Any, ...]] = set()

    def _add(
        section: str,
        title: str,
        description: str,
        w_type: WidgetType,
        c_type: ChartType | None,
        desired_w: int,
        desired_h: int,
        config: dict[str, Any],
        reason: str,
        sig: tuple[Any, ...],
        item_warnings: list[str] | None = None,
    ) -> None:
        if section not in preferred or sig in seen_signatures or len(candidates) >= max_widgets:
            return
        seen_signatures.add(sig)
        if section not in sections_available:
            sections_available.append(section)
        candidates.append(
            {
                "section": section,
                "title": title[:150],
                "description": description,
                "widget_type": w_type,
                "chart_type": c_type,
                "desired_w": desired_w,
                "desired_h": desired_h,
                "data_source": widget_source,
                "configuration": config,
                "display_options": {},
                "reason": reason,
                "warnings": item_warnings or [],
                "ready_to_generate": True,
            }
        )

    # 1. Overview KPIs (always factual counts first; numeric metrics only for true measures)
    _add(
        "kpis",
        "Total Records",
        "Total matching rows in the selected dataset source.",
        WidgetType.KPI,
        None,
        3,
        2,
        {"metric": {"function": "COUNT", "alias": "total_records"}, "number_format": "compact"},
        "Baseline dataset volume summary.",
        ("kpi", "COUNT", None),
    )

    for idx, col_name in enumerate(num_cols[:2]):
        _add(
            "kpis",
            f"Total {col_name}",
            f"Aggregate sum of '{col_name}'.",
            WidgetType.KPI,
            None,
            3,
            2,
            {
                "metric": {"column": col_name, "function": "SUM", "alias": f"sum_{col_name}"},
                "number_format": "compact",
            },
            f"Selected '{col_name}' as a primary non-identifier numeric measure.",
            ("kpi", "SUM", col_name),
        )
        if idx == 0:
            _add(
                "kpis",
                f"Average {col_name}",
                f"Arithmetic mean of '{col_name}'.",
                WidgetType.KPI,
                None,
                3,
                2,
                {
                    "metric": {"column": col_name, "function": "AVG", "alias": f"avg_{col_name}"},
                    "number_format": "number",
                },
                f"Central tendency summary for numeric measure '{col_name}'.",
                ("kpi", "AVG", col_name),
            )

    if not num_cols and (cat_entries or id_cols):
        primary_key_col = cat_entries[0]["column_name"] if cat_entries else id_cols[0]
        _add(
            "kpis",
            f"Unique {primary_key_col}",
            f"Distinct non-null values in '{primary_key_col}'.",
            WidgetType.KPI,
            None,
            3,
            2,
            {
                "metric": {
                    "column": primary_key_col,
                    "function": "COUNT_DISTINCT",
                    "alias": f"distinct_{primary_key_col}",
                },
                "number_format": "compact",
            },
            f"Distinct entity count for '{primary_key_col}' without numeric coercion.",
            ("kpi", "COUNT_DISTINCT", primary_key_col),
        )

    # 2. Data Quality overview widget when profile exists or issues present
    if profile is not None:
        _add(
            "quality",
            "Data Quality Overview",
            "Automated completeness, formatting, uniqueness, and validity findings.",
            WidgetType.QUALITY,
            None,
            12 if len(num_cols) < 1 else 6,
            4,
            {"max_issues": 10, "min_severity": "INFO"},
            (
                f"Version has {profile.issue_count} recorded quality issue(s) across "
                f"{profile.columns_with_issues} column(s)."
            ),
            ("quality", str(profile.id)),
        )

    # 3. Time-series Trends (strictly requires verified temporal column)
    trend_rels = [
        r
        for r in rel_summary.get("relationships", [])
        if r["relationship_type"] == "temporal_numeric_series"
    ]
    if trend_rels:
        tr = trend_rels[0]
        t_col, m_col = tr["columns"][0], tr["columns"][1]
        gran = tr["summary"].get("recommended_granularity", "month")
        _add(
            "trends",
            f"{m_col} over Time ({gran.title()})",
            f"Time trend tracking SUM and AVG of '{m_col}' across '{t_col}'.",
            WidgetType.CHART,
            ChartType.LINE,
            6,
            4,
            {
                "mode": "time_series",
                "date_column": t_col,
                "granularity": gran,
                "missing_periods": "omit",
                "measures": [
                    {"column": m_col, "function": "SUM", "alias": f"sum_{m_col}"},
                    {"column": m_col, "function": "AVG", "alias": f"avg_{m_col}"},
                ],
            },
            tr["explanation"],
            ("line", t_col, m_col),
        )
    elif temp_cols:
        t_col = temp_cols[0]
        measures = (
            [{"column": num_cols[0], "function": "SUM", "alias": f"sum_{num_cols[0]}"}]
            if num_cols
            else [{"function": "COUNT", "alias": "record_count"}]
        )
        _add(
            "trends",
            f"Records over Time ({t_col})",
            f"Temporal progression along '{t_col}'.",
            WidgetType.CHART,
            ChartType.AREA,
            6,
            4,
            {
                "mode": "time_series",
                "date_column": t_col,
                "granularity": "month",
                "missing_periods": "omit",
                "measures": measures,
            },
            f"Temporal column '{t_col}' supports chronological trend inspection.",
            ("area", t_col, measures[0].get("column")),
        )

    # 4. Category Breakdowns (bounded cardinality; Pie/Donut ONLY when distinct <= 8)
    cat_num_rels = [
        r
        for r in rel_summary.get("relationships", [])
        if r["relationship_type"] == "categorical_numeric_variation"
    ]
    suitable_cats = [c for c in cat_entries if 2 <= c["distinct_count"] <= 25]

    if cat_num_rels:
        top_rel = cat_num_rels[0]
        dim_c, meas_c = top_rel["columns"][0], top_rel["columns"][1]
        _add(
            "breakdowns",
            f"{meas_c} by {dim_c}",
            f"Category comparison of '{meas_c}' across '{dim_c}'.",
            WidgetType.CHART,
            ChartType.BAR,
            6,
            4,
            {
                "variant": "vertical",
                "dimension_column": dim_c,
                "measures": [{"column": meas_c, "function": "SUM", "alias": f"sum_{meas_c}"}],
                "sort_order": "desc",
                "limit": 15,
            },
            top_rel["explanation"],
            ("bar", dim_c, meas_c),
        )
    elif suitable_cats:
        dim_c = suitable_cats[0]["column_name"]
        meas = (
            {"column": num_cols[0], "function": "SUM", "alias": f"sum_{num_cols[0]}"}
            if num_cols
            else {"function": "COUNT", "alias": "record_count"}
        )
        _add(
            "breakdowns",
            f"Breakdown by {dim_c}",
            f"Frequency or metric breakdown across '{dim_c}'.",
            WidgetType.CHART,
            ChartType.BAR,
            6,
            4,
            {
                "variant": "horizontal",
                "dimension_column": dim_c,
                "measures": [meas],
                "sort_order": "desc",
                "limit": 15,
            },
            f"Low-to-medium cardinality column '{dim_c}' supports interpretable grouping.",
            ("bar", dim_c, meas.get("column")),
        )

    small_cats = [c for c in suitable_cats if 2 <= c["distinct_count"] <= 8]
    if small_cats:
        pie_col = small_cats[-1] if len(small_cats) > 1 else small_cats[0]
        p_name = pie_col["column_name"]
        p_meas = {"function": "COUNT", "alias": "record_count"}
        _add(
            "breakdowns",
            f"Share by {p_name}",
            f"Proportional share across {pie_col['distinct_count']} categories in '{p_name}'.",
            WidgetType.CHART,
            ChartType.DONUT,
            6,
            4,
            {
                "dimension_column": p_name,
                "measure": p_meas,
                "max_slices": 8,
                "group_other_slices": True,
            },
            (
                f"'{p_name}' has {pie_col['distinct_count']} distinct categories (<= 8), "
                "fitting donut composition."
            ),
            ("donut", p_name, "COUNT"),
        )

    # 5. Numeric Histogram Distribution
    if num_cols:
        _add(
            "distributions",
            f"Distribution of {num_cols[0]}",
            f"10-bin frequency histogram of numeric values in '{num_cols[0]}'.",
            WidgetType.CHART,
            ChartType.HISTOGRAM,
            6,
            4,
            {"column": num_cols[0], "bins": 10},
            f"Shows empirical distribution and spread of numeric column '{num_cols[0]}'.",
            ("histogram", num_cols[0]),
        )

    # 6. Multi-dimensional comparison (grouped bar) when 2 low-card dimensions + 1 measure exist
    multi_cats = [c["column_name"] for c in suitable_cats if c["distinct_count"] <= 10]
    if len(multi_cats) >= 2 and num_cols:
        _add(
            "comparisons",
            f"{num_cols[0]} by {multi_cats[0]} and {multi_cats[1]}",
            "Cross-category comparison across two dimensions.",
            WidgetType.CHART,
            ChartType.BAR,
            6,
            4,
            {
                "variant": "grouped",
                "dimension_column": multi_cats[0],
                "series_column": multi_cats[1],
                "measures": [
                    {"column": num_cols[0], "function": "AVG", "alias": f"avg_{num_cols[0]}"}
                ],
                "sort_order": "desc",
                "limit": 12,
            },
            (
                f"Compatible low-cardinality dimensions '{multi_cats[0]}' and '{multi_cats[1]}' "
                "support grouped comparison."
            ),
            ("grouped_bar", multi_cats[0], multi_cats[1], num_cols[0]),
        )

    # 7. Correlations: Scatter & Correlation Matrix Heatmap
    corr_rels = [
        r
        for r in rel_summary.get("relationships", [])
        if r["relationship_type"] == "numeric_correlation"
    ]
    if len(num_cols) >= 2:
        if corr_rels:
            pair_cols = corr_rels[0]["columns"]
            scatter_x, scatter_y = pair_cols[0], pair_cols[1]
            reason = corr_rels[0]["explanation"]
        else:
            scatter_x, scatter_y = num_cols[0], num_cols[1]
            reason = f"Inspect numeric relationship between '{scatter_x}' and '{scatter_y}'."
        _add(
            "correlations",
            f"{scatter_y} vs {scatter_x}",
            f"Scatter relationship between '{scatter_x}' and '{scatter_y}'.",
            WidgetType.CHART,
            ChartType.SCATTER,
            6,
            4,
            {
                "x_column": scatter_x,
                "y_column": scatter_y,
                "color_by_column": suitable_cats[0]["column_name"] if suitable_cats else None,
                "limit": 250,
            },
            reason,
            ("scatter", scatter_x, scatter_y),
        )

    if len(num_cols) >= 3:
        matrix_cols = num_cols[:6]
        _add(
            "correlations",
            "Numeric Correlation Heatmap",
            "Pairwise Pearson correlation matrix across eligible numeric measures.",
            WidgetType.CHART,
            ChartType.HEATMAP,
            6,
            4,
            {
                "mode": "correlation_matrix",
                "columns": matrix_cols,
                "correlation_method": "pearson",
            },
            f"Summarizes pairwise linear correlations across {len(matrix_cols)} numeric measures.",
            ("heatmap", tuple(matrix_cols)),
        )

    # 8. Overview Table Widget (bounded columns + rows)
    table_cols = [d.name for d in descriptors[:6]]
    _add(
        "overview",
        "Dataset Sample Records",
        "Paginated bounded inspection table of source records.",
        WidgetType.TABLE,
        None,
        12,
        5,
        {
            "columns": table_cols,
            "sort_by": table_cols[0],
            "sort_order": "asc",
            "page_size": 20,
        },
        "Provides tabular row inspection alongside summary visuals.",
        ("table", tuple(table_cols)),
    )

    # Assign deterministic 12-column grid positions without overlap
    desired_sizes = [
        (c["widget_type"], c["chart_type"], c["desired_w"], c["desired_h"]) for c in candidates
    ]
    placements = auto_pack_grid_boxes(desired_sizes, grid_columns=grid_cfg.columns)

    final_recs: list[dict[str, Any]] = []
    for item, (px, py, pw, ph, order) in zip(candidates, placements, strict=True):
        final_recs.append(
            {
                "section": item["section"],
                "title": item["title"],
                "description": item["description"],
                "widget_type": item["widget_type"],
                "chart_type": item["chart_type"],
                "position_x": px,
                "position_y": py,
                "width": pw,
                "height": ph,
                "display_order": order,
                "data_source": item["data_source"].model_dump(mode="json"),
                "configuration": item["configuration"],
                "display_options": item["display_options"],
                "reason": item["reason"],
                "warnings": item["warnings"],
                "ready_to_generate": True,
            }
        )

    return {
        "project_id": project_id,
        "dataset_id": source.dataset.id,
        "dataset_version_id": source.version.id,
        "cleaning_run_id": source.cleaning_run.id if source.cleaning_run else None,
        "source_kind": source.source_kind,
        "source_checksum_sha256": source.source_checksum_sha256,
        "can_generate": len(final_recs) > 0,
        "sections_available": sections_available,
        "layout_config": grid_cfg.model_dump(mode="json"),
        "recommendations": final_recs,
        "warnings": warnings,
    }
