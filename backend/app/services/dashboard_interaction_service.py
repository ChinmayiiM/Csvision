"""Declarative widget interaction validation (acyclic DAG checks) and safe execution."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import ValidationError
from app.models.enums import ChartType, WidgetType
from app.schemas.analytics import FilterGroup, FilterOperator, FilterRule
from app.schemas.dashboard_customization import (
    WidgetInteractionExecuteRequest,
    WidgetInteractionSpec,
    assert_config_bounds,
)
from app.services.analytics_source import (
    ColumnDescriptor,
    inspect_parquet_descriptors,
    resolve_analytical_source,
)
from app.services.dashboard_data_service import execute_widget_data
from app.services.permission_service import ActorIdentity, ProjectPermission
from app.services.widget_validation_service import (
    descriptor_filter_family,
    supported_filter_operators_for_descriptor,
)
from app.storage.base import StorageBackend
from app.utils.duckdb_helpers import duckdb_connection, materialized_storage_file

_NON_DRILLABLE_CHARTS = frozenset({ChartType.HISTOGRAM, ChartType.SCATTER})


def _widget_field(widget: Any, key: str, default: Any = None) -> Any:
    if isinstance(widget, dict):
        return widget.get(key, default)
    return getattr(widget, key, default)


def _uuid_str(val: Any) -> str | None:
    if val is None:
        return None
    return str(val)


def _load_widget_descriptors(
    db: Session,
    actor: ActorIdentity,
    storage: StorageBackend,
    settings: Settings,
    widget: Any,
    cache: dict[tuple[str, str, str | None], dict[str, ColumnDescriptor]],
) -> dict[str, ColumnDescriptor]:
    ds_id = _widget_field(widget, "dataset_id")
    ver_id = _widget_field(widget, "dataset_version_id")
    clean_id = _widget_field(widget, "cleaning_run_id")
    if ds_id is None or ver_id is None:
        return {}
    key = (str(ds_id), str(ver_id), str(clean_id) if clean_id else None)
    if key in cache:
        return cache[key]
    src = resolve_analytical_source(
        db,
        actor,
        storage,
        dataset_id=ds_id if isinstance(ds_id, uuid.UUID) else uuid.UUID(str(ds_id)),
        version_id=ver_id if isinstance(ver_id, uuid.UUID) else uuid.UUID(str(ver_id)),
        cleaning_run_id=(
            clean_id
            if (clean_id is None or isinstance(clean_id, uuid.UUID))
            else uuid.UUID(str(clean_id))
        ),
        permission=ProjectPermission.INSPECT_DATA,
    )
    with (
        materialized_storage_file(storage, src.storage_key, settings.CSV_TEMP_DIR) as pq,
        duckdb_connection(settings.CSV_TEMP_DIR) as conn,
    ):
        _descs, by_name = inspect_parquet_descriptors(conn, pq, src.schema_columns_raw)
    cache[key] = by_name
    return by_name


def extract_interactions_from_widgets(widgets: list[Any]) -> list[dict[str, Any]]:
    """Collect normalized interaction specs stored inside widget display_options."""
    collected: list[dict[str, Any]] = []
    for w in widgets:
        disp = _widget_field(w, "display_options") or {}
        if isinstance(disp, dict) and disp.get("interactions"):
            for item in disp["interactions"]:
                collected.append(dict(item))
    return collected


def validate_dashboard_interactions(
    db: Session,
    actor: ActorIdentity,
    storage: StorageBackend,
    settings: Settings,
    *,
    widgets: list[Any],
    interactions: list[WidgetInteractionSpec],
    default_filters: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Validate declarative interaction specs, schema/type bindings, and DAG acyclicity."""
    if len(interactions) > settings.DASHBOARD_MAX_INTERACTIONS:
        raise ValidationError(
            f"Dashboard cannot configure more than {settings.DASHBOARD_MAX_INTERACTIONS} "
            "widget interactions.",
            details={"code": "INVALID_WIDGET_INTERACTION"},
        )

    assert_config_bounds(
        [item.model_dump(mode="json") for item in interactions],
        max_depth=settings.DASHBOARD_MAX_CONFIG_DEPTH,
        max_bytes=settings.DASHBOARD_MAX_CONFIG_BYTES,
        error_code="INVALID_WIDGET_INTERACTION",
        context="Dashboard interactions",
    )

    widgets_by_id: dict[str, Any] = {}
    for w in widgets:
        wid = _uuid_str(_widget_field(w, "id"))
        if wid:
            widgets_by_id[wid] = w

    mapped_filter_cols_by_ds: dict[str, set[str]] = {}
    for df in default_filters or []:
        for m in df.get("mappings") or []:
            ds_s = str(m.get("dataset_id", ""))
            col_s = str(m.get("column", ""))
            if ds_s and col_s:
                mapped_filter_cols_by_ds.setdefault(ds_s, set()).add(col_s)

    seen_ids: set[str] = set()
    schema_cache: dict[tuple[str, str, str | None], dict[str, ColumnDescriptor]] = {}
    edges: dict[str, list[tuple[str, int]]] = {}

    for spec in interactions:
        if spec.interaction_id in seen_ids:
            raise ValidationError(
                f"Duplicate widget interaction_id '{spec.interaction_id}'.",
                details={
                    "code": "INVALID_WIDGET_INTERACTION",
                    "interaction_id": spec.interaction_id,
                },
            )
        seen_ids.add(spec.interaction_id)

        if spec.max_depth > settings.DASHBOARD_MAX_INTERACTION_DEPTH:
            raise ValidationError(
                f"Interaction '{spec.interaction_id}' max_depth {spec.max_depth} exceeds "
                f"platform limit {settings.DASHBOARD_MAX_INTERACTION_DEPTH}.",
                details={
                    "code": "INVALID_WIDGET_INTERACTION",
                    "interaction_id": spec.interaction_id,
                },
            )
        if len(spec.targets) > settings.DASHBOARD_MAX_INTERACTION_TARGETS:
            raise ValidationError(
                f"Interaction '{spec.interaction_id}' exceeds maximum target count "
                f"({settings.DASHBOARD_MAX_INTERACTION_TARGETS}).",
                details={
                    "code": "INVALID_WIDGET_INTERACTION",
                    "interaction_id": spec.interaction_id,
                },
            )

        src_wid = str(spec.source_widget_id)
        src_widget = widgets_by_id.get(src_wid)
        if src_widget is None:
            raise ValidationError(
                f"Interaction '{spec.interaction_id}' references unknown source widget "
                f"'{src_wid}'.",
                details={
                    "code": "INVALID_WIDGET_INTERACTION",
                    "interaction_id": spec.interaction_id,
                },
            )

        src_type_raw = _widget_field(src_widget, "widget_type")
        src_type = (
            src_type_raw if isinstance(src_type_raw, WidgetType) else WidgetType(src_type_raw)
        )

        src_descs: dict[str, ColumnDescriptor] = {}
        if spec.operation != "reset":
            if src_type in (WidgetType.TEXT, WidgetType.QUALITY):
                raise ValidationError(
                    f"Widget type '{src_type.value}' cannot be an interaction source for "
                    f"'{spec.operation}'.",
                    details={
                        "code": "INVALID_WIDGET_INTERACTION",
                        "interaction_id": spec.interaction_id,
                    },
                )
            src_descs = _load_widget_descriptors(
                db, actor, storage, settings, src_widget, schema_cache
            )
            if not src_descs:
                raise ValidationError(
                    f"Interaction '{spec.interaction_id}' source widget has no dataset source.",
                    details={"code": "INVALID_WIDGET_INTERACTION"},
                )
            assert spec.source_field is not None
            if spec.source_field not in src_descs:
                raise ValidationError(
                    f"Interaction '{spec.interaction_id}' source_field '{spec.source_field}' "
                    "does not exist in source widget dataset.",
                    details={
                        "code": "INVALID_FIELD_BINDING",
                        "interaction_id": spec.interaction_id,
                        "column": spec.source_field,
                    },
                )

        seen_targets: set[str] = set()
        for tgt in spec.targets:
            tgt_wid = str(tgt.target_widget_id)
            if tgt_wid in seen_targets:
                raise ValidationError(
                    f"Interaction '{spec.interaction_id}' lists duplicate target widget "
                    f"'{tgt_wid}'.",
                    details={"code": "INVALID_WIDGET_INTERACTION"},
                )
            seen_targets.add(tgt_wid)

            tgt_widget = widgets_by_id.get(tgt_wid)
            if tgt_widget is None:
                raise ValidationError(
                    f"Interaction '{spec.interaction_id}' references unauthorized or unknown "
                    f"target widget '{tgt_wid}'.",
                    details={
                        "code": "INVALID_WIDGET_INTERACTION",
                        "interaction_id": spec.interaction_id,
                    },
                )

            if spec.operation == "filter" and tgt_wid == src_wid:
                raise ValidationError(
                    f"Interaction '{spec.interaction_id}' cannot filter its own source widget.",
                    details={"code": "INVALID_WIDGET_INTERACTION"},
                )

            if spec.operation == "reset":
                continue

            tgt_ds_id = _uuid_str(_widget_field(tgt_widget, "dataset_id"))
            if tgt_ds_id is None:
                raise ValidationError(
                    f"Target widget '{tgt_wid}' has no dataset source and cannot participate "
                    "in filter/drill_down interactions.",
                    details={"code": "INCOMPATIBLE_DATA_SOURCE"},
                )
            if tgt.target_dataset_id is not None and str(tgt.target_dataset_id) != tgt_ds_id:
                raise ValidationError(
                    f"Interaction '{spec.interaction_id}' target_dataset_id mismatch for widget "
                    f"'{tgt_wid}'.",
                    details={"code": "INVALID_WIDGET_INTERACTION"},
                )

            tgt_descs = _load_widget_descriptors(
                db, actor, storage, settings, tgt_widget, schema_cache
            )
            assert spec.source_field is not None
            src_desc = src_descs[spec.source_field]
            src_family = descriptor_filter_family(src_desc)

            tgt_ds_cfg = _widget_field(tgt_widget, "data_source_config") or {}
            allowed_cols = set(tgt_ds_cfg.get("allowed_filter_columns") or [])
            mapped_cols = mapped_filter_cols_by_ds.get(tgt_ds_id, set())
            permitted_cols = allowed_cols | mapped_cols

            if spec.operation == "filter":
                assert tgt.target_column is not None
                if tgt.target_column not in tgt_descs:
                    raise ValidationError(
                        f"Interaction '{spec.interaction_id}' target_column '{tgt.target_column}' "
                        f"does not exist on target widget '{tgt_wid}'.",
                        details={"code": "INVALID_FIELD_BINDING", "column": tgt.target_column},
                    )
                if tgt.target_column not in permitted_cols:
                    raise ValidationError(
                        f"Interaction target_column '{tgt.target_column}' is not in target "
                        "widget's allowed_filter_columns or mapped dashboard filters.",
                        details={
                            "code": "INVALID_WIDGET_INTERACTION",
                            "column": tgt.target_column,
                        },
                    )
                tgt_desc = tgt_descs[tgt.target_column]
                tgt_family = descriptor_filter_family(tgt_desc)
                if src_family != tgt_family:
                    raise ValidationError(
                        f"Interaction '{spec.interaction_id}' cannot map {src_family} field "
                        f"'{spec.source_field}' to {tgt_family} column '{tgt.target_column}'.",
                        details={"code": "INVALID_WIDGET_INTERACTION"},
                    )
                op_enum = FilterOperator(tgt.filter_operator)
                if op_enum not in supported_filter_operators_for_descriptor(tgt_desc):
                    raise ValidationError(
                        f"Interaction operator '{op_enum.value}' is incompatible with "
                        f"column '{tgt.target_column}' ({tgt_desc.inferred_type}).",
                        details={"code": "INVALID_WIDGET_INTERACTION"},
                    )

            elif spec.operation == "drill_down":
                tgt_type_raw = _widget_field(tgt_widget, "widget_type")
                tgt_type = (
                    tgt_type_raw
                    if isinstance(tgt_type_raw, WidgetType)
                    else WidgetType(tgt_type_raw)
                )
                tgt_chart_raw = _widget_field(tgt_widget, "chart_type")
                tgt_chart = (
                    None
                    if tgt_chart_raw is None
                    else (
                        tgt_chart_raw
                        if isinstance(tgt_chart_raw, ChartType)
                        else ChartType(tgt_chart_raw)
                    )
                )
                if tgt_type in (WidgetType.KPI, WidgetType.QUALITY, WidgetType.TEXT) or (
                    tgt_chart in _NON_DRILLABLE_CHARTS
                ):
                    raise ValidationError(
                        f"Target widget '{tgt_wid}' type does not support grouped drill_down.",
                        details={"code": "INVALID_WIDGET_INTERACTION"},
                    )
                assert tgt.drill_down_column is not None
                if tgt.drill_down_column not in tgt_descs:
                    raise ValidationError(
                        f"Drill-down column '{tgt.drill_down_column}' does not exist in target "
                        f"widget '{tgt_wid}'.",
                        details={"code": "INVALID_FIELD_BINDING", "column": tgt.drill_down_column},
                    )
                if tgt.drill_down_column == spec.source_field and tgt_wid == src_wid:
                    raise ValidationError(
                        "Drill-down column must differ from source_field for self-drill-down.",
                        details={"code": "INVALID_WIDGET_INTERACTION"},
                    )
                filter_col = tgt.target_column or spec.source_field
                if filter_col not in tgt_descs:
                    raise ValidationError(
                        f"Drill-down filter column '{filter_col}' does not exist on target "
                        f"widget '{tgt_wid}'.",
                        details={"code": "INVALID_FIELD_BINDING", "column": filter_col},
                    )
                if tgt_wid != src_wid and filter_col not in permitted_cols:
                    raise ValidationError(
                        f"Cross-widget drill-down column '{filter_col}' must be in target "
                        "widget's allowed_filter_columns or mapped dashboard filters.",
                        details={"code": "INVALID_WIDGET_INTERACTION"},
                    )
                if descriptor_filter_family(tgt_descs[filter_col]) != src_family:
                    raise ValidationError(
                        "Drill-down source_field and target_column types are incompatible.",
                        details={"code": "INVALID_WIDGET_INTERACTION"},
                    )

            if spec.enabled and tgt_wid != src_wid:
                edges.setdefault(src_wid, []).append((tgt_wid, spec.max_depth))

    # Cycle detection (3-color DFS) & path depth check
    color: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done

    def _dfs_cycle(node: str, trail: list[str]) -> None:
        color[node] = 1
        for nxt, _d in edges.get(node, []):
            state = color.get(nxt, 0)
            if state == 1:
                cycle = [*trail[trail.index(nxt) :], nxt] if nxt in trail else [*trail, nxt]
                raise ValidationError(
                    f"Cyclic widget interaction graph detected: {' -> '.join(cycle)}.",
                    details={"code": "INVALID_WIDGET_INTERACTION", "cycle": cycle},
                )
            if state == 0:
                _dfs_cycle(nxt, [*trail, nxt])
        color[node] = 2

    for start in list(edges.keys()):
        if color.get(start, 0) == 0:
            _dfs_cycle(start, [start])

    memo_depth: dict[str, int] = {}

    def _longest_chain(node: str) -> int:
        if node in memo_depth:
            return memo_depth[node]
        best = 0
        for nxt, allowed_d in edges.get(node, []):
            d = 1 + _longest_chain(nxt)
            if d > allowed_d or d > settings.DASHBOARD_MAX_INTERACTION_DEPTH:
                raise ValidationError(
                    f"Widget interaction chain depth {d} exceeds allowed maximum "
                    f"({min(allowed_d, settings.DASHBOARD_MAX_INTERACTION_DEPTH)}).",
                    details={"code": "INVALID_WIDGET_INTERACTION", "depth": d},
                )
            best = max(best, d)
        memo_depth[node] = best
        return best

    max_chain_depth = 0
    for start in edges:
        max_chain_depth = max(max_chain_depth, _longest_chain(start))

    return {
        "valid": True,
        "interaction_count": len(interactions),
        "max_chain_depth": max_chain_depth,
    }


def apply_interactions_to_widgets(
    widgets: list[Any],
    interactions: list[WidgetInteractionSpec],
) -> None:
    """Persist interaction rules cleanly inside each source widget's display_options."""
    by_src: dict[str, list[dict[str, Any]]] = {}
    for spec in interactions:
        by_src.setdefault(str(spec.source_widget_id), []).append(spec.model_dump(mode="json"))

    for w in widgets:
        wid = str(w.id)
        opts = dict(w.display_options or {})
        opts["schema_version"] = max(2, int(opts.get("schema_version", 2)))
        src_rules = by_src.get(wid, [])
        if src_rules:
            opts["interactions"] = src_rules
        else:
            opts.pop("interactions", None)
        w.display_options = opts


def execute_widget_interaction(
    db: Session,
    actor: ActorIdentity,
    settings: Settings,
    storage: StorageBackend,
    *,
    dashboard_id: uuid.UUID,
    project_id: uuid.UUID,
    workspace_id: uuid.UUID,
    widgets_snapshot: list[dict[str, Any]],
    default_filters: list[dict[str, Any]],
    request: WidgetInteractionExecuteRequest,
) -> dict[str, Any]:
    """Execute one configured interaction against target widgets using Phase 5 filter engine."""
    if request.depth > settings.DASHBOARD_MAX_INTERACTION_DEPTH:
        raise ValidationError(
            f"Interaction depth {request.depth} exceeds platform limit "
            f"{settings.DASHBOARD_MAX_INTERACTION_DEPTH}.",
            details={"code": "INVALID_WIDGET_INTERACTION"},
        )

    widgets_by_id = {str(w["id"]): w for w in widgets_snapshot}
    src_w = widgets_by_id.get(str(request.source_widget_id))
    if src_w is None:
        raise ValidationError(
            "Source widget not found in active dashboard snapshot.",
            details={"code": "INVALID_WIDGET_INTERACTION"},
        )

    src_interactions = (src_w.get("display_options") or {}).get("interactions") or []
    raw_match = next(
        (item for item in src_interactions if item.get("interaction_id") == request.interaction_id),
        None,
    )
    if raw_match is None:
        raise ValidationError(
            f"Interaction '{request.interaction_id}' is not registered on source widget "
            f"'{request.source_widget_id}'.",
            details={"code": "INVALID_WIDGET_INTERACTION"},
        )

    spec = WidgetInteractionSpec.model_validate(raw_match)
    if not spec.enabled:
        raise ValidationError(
            f"Interaction '{spec.interaction_id}' is currently disabled.",
            details={"code": "INVALID_WIDGET_INTERACTION"},
        )
    if request.depth > spec.max_depth:
        raise ValidationError(
            f"Interaction depth {request.depth} exceeds configured max_depth {spec.max_depth}.",
            details={"code": "INVALID_WIDGET_INTERACTION"},
        )

    if spec.operation == "reset":
        results: list[dict[str, Any]] = []
        for tgt in spec.targets:
            tw = widgets_by_id.get(str(tgt.target_widget_id))
            if tw is None:
                continue
            results.append(
                execute_widget_data(
                    db,
                    actor,
                    settings,
                    storage,
                    dashboard_id=dashboard_id,
                    widget_id=uuid.UUID(str(tw["id"])),
                    project_id=project_id,
                    workspace_id=workspace_id,
                    title=str(tw["title"]),
                    widget_type=WidgetType(tw["widget_type"]),
                    chart_type=ChartType(tw["chart_type"]) if tw.get("chart_type") else None,
                    dataset_id=uuid.UUID(tw["dataset_id"]) if tw.get("dataset_id") else None,
                    dataset_version_id=uuid.UUID(tw["dataset_version_id"])
                    if tw.get("dataset_version_id")
                    else None,
                    cleaning_run_id=uuid.UUID(tw["cleaning_run_id"])
                    if tw.get("cleaning_run_id")
                    else None,
                    expected_source_checksum=tw.get("expected_source_checksum"),
                    configuration=dict(tw.get("configuration") or {}),
                    data_source_config=dict(tw.get("data_source_config") or {}),
                    dashboard_default_filters=default_filters,
                    use_cache=False,
                )
            )
        return {
            "dashboard_id": dashboard_id,
            "interaction_id": spec.interaction_id,
            "operation": spec.operation,
            "depth": request.depth,
            "reset_filters": True,
            "target_results": results,
            "warnings": [],
        }

    # Filter or drill_down requires a selected_value / selected_values
    if request.selected_value is None and not request.selected_values:
        raise ValidationError(
            f"Interaction operation '{spec.operation}' requires 'selected_value' or "
            "'selected_values'.",
            details={"code": "INVALID_WIDGET_INTERACTION"},
        )

    results = []
    warnings: list[str] = []
    for tgt in spec.targets:
        tw = widgets_by_id.get(str(tgt.target_widget_id))
        if tw is None:
            warnings.append(f"Skipped missing target widget '{tgt.target_widget_id}'.")
            continue

        cfg_copy = dict(tw.get("configuration") or {})
        ds_cfg_copy = dict(tw.get("data_source_config") or {})
        allowed_cols = list(ds_cfg_copy.get("allowed_filter_columns") or [])
        filter_col = tgt.target_column or spec.source_field
        assert filter_col is not None

        if spec.operation == "drill_down":
            assert tgt.drill_down_column is not None
            # For controlled self/cross drill-down, replace primary grouping dimension cleanly
            w_t = WidgetType(tw["widget_type"])
            c_t = ChartType(tw["chart_type"]) if tw.get("chart_type") else None
            if w_t == WidgetType.TABLE:
                cols = list(cfg_copy.get("columns") or [])
                if tgt.drill_down_column not in cols:
                    cfg_copy["columns"] = [*cols, tgt.drill_down_column]
            elif c_t in (ChartType.BAR, ChartType.PIE, ChartType.DONUT):
                cfg_copy["dimension_column"] = tgt.drill_down_column
            elif c_t in (ChartType.LINE, ChartType.AREA):
                if cfg_copy.get("mode", "time_series") == "time_series":
                    cfg_copy["group_by_column"] = tgt.drill_down_column
                else:
                    cfg_copy["dimension_column"] = tgt.drill_down_column
            elif c_t == ChartType.HEATMAP and cfg_copy.get("mode") == "grouped_matrix":
                cfg_copy["row_column"] = tgt.drill_down_column

            if filter_col not in allowed_cols:
                ds_cfg_copy["allowed_filter_columns"] = [*allowed_cols, filter_col]

        op_enum = FilterOperator(tgt.filter_operator)
        in_values = (
            request.selected_values
            if request.selected_values is not None
            else ([request.selected_value] if request.selected_value is not None else None)
        )
        rule = FilterRule(
            column=filter_col,
            operator=op_enum,
            value=None
            if op_enum in (FilterOperator.IN, FilterOperator.BETWEEN)
            else request.selected_value,
            values=in_values if op_enum in (FilterOperator.IN, FilterOperator.BETWEEN) else None,
        )
        runtime_grp = FilterGroup(logic="AND", conditions=[rule])

        target_res = execute_widget_data(
            db,
            actor,
            settings,
            storage,
            dashboard_id=dashboard_id,
            widget_id=uuid.UUID(str(tw["id"])),
            project_id=project_id,
            workspace_id=workspace_id,
            title=str(tw["title"]),
            widget_type=WidgetType(tw["widget_type"]),
            chart_type=ChartType(tw["chart_type"]) if tw.get("chart_type") else None,
            dataset_id=uuid.UUID(tw["dataset_id"]) if tw.get("dataset_id") else None,
            dataset_version_id=uuid.UUID(tw["dataset_version_id"])
            if tw.get("dataset_version_id")
            else None,
            cleaning_run_id=uuid.UUID(tw["cleaning_run_id"]) if tw.get("cleaning_run_id") else None,
            expected_source_checksum=tw.get("expected_source_checksum"),
            configuration=cfg_copy,
            data_source_config=ds_cfg_copy,
            dashboard_default_filters=default_filters,
            runtime_filters=runtime_grp,
            use_cache=False,
        )
        results.append(target_res)

    return {
        "dashboard_id": dashboard_id,
        "interaction_id": spec.interaction_id,
        "operation": spec.operation,
        "depth": request.depth,
        "reset_filters": False,
        "target_results": results,
        "warnings": warnings,
    }
