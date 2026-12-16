"""Centralized Phase 7 validator for layout, theme, widgets, filters & interactions."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import AppError, ConflictError, ValidationError
from app.models.dashboard import Dashboard
from app.models.dashboard_widget import DashboardWidget
from app.models.enums import ChartType, WidgetType
from app.schemas.dashboard import (
    DashboardFilterSpec,
    LayoutGridConfig,
    WidgetSourceSpec,
)
from app.schemas.dashboard_customization import (
    DashboardConfigurationPatchRequest,
    WidgetInteractionSpec,
)
from app.services.dashboard_interaction_service import (
    extract_interactions_from_widgets,
    validate_dashboard_interactions,
)
from app.services.dashboard_layout_service import LayoutBox, validate_responsive_layout
from app.services.dashboard_theme_service import validate_and_normalize_theme
from app.services.permission_service import ActorIdentity
from app.services.widget_validation_service import (
    validate_dashboard_filters,
    validate_widget_definition,
)
from app.storage.base import StorageBackend


@dataclass(slots=True)
class SimulatedDashboardState:
    """In-memory proposed state assembled cleanly for non-persisted validate/preview/commit."""

    name: str
    description: str | None
    layout_config: dict[str, Any]
    theme_config: dict[str, Any]
    default_filters: list[dict[str, Any]]
    metadata: dict[str, Any]
    widgets: list[dict[str, Any]]
    interactions: list[dict[str, Any]]
    layout_validation: dict[str, Any] | None
    filter_compatibility: list[dict[str, Any]]
    interaction_validation: dict[str, Any] | None
    errors: list[dict[str, Any]]
    warnings: list[dict[str, Any]]


def _widget_to_sim_dict(w: DashboardWidget) -> dict[str, Any]:
    return {
        "id": w.id,
        "workspace_id": w.workspace_id,
        "project_id": w.project_id,
        "dashboard_id": w.dashboard_id,
        "dataset_id": w.dataset_id,
        "dataset_version_id": w.dataset_version_id,
        "cleaning_run_id": w.cleaning_run_id,
        "expected_source_checksum": w.expected_source_checksum,
        "title": w.title,
        "description": w.description,
        "widget_type": w.widget_type,
        "chart_type": w.chart_type,
        "position_x": w.position_x,
        "position_y": w.position_y,
        "width": w.width,
        "height": w.height,
        "display_order": w.display_order,
        "configuration": copy.deepcopy(w.configuration or {}),
        "data_source_config": copy.deepcopy(w.data_source_config or {}),
        "display_options": copy.deepcopy(w.display_options or {}),
        "is_visible": w.is_visible,
    }


def _issue_from_exc(
    exc: Exception,
    *,
    default_code: str,
    path: str,
    suggestion: str | None = None,
) -> dict[str, Any]:
    code = default_code
    if isinstance(exc, AppError) and isinstance(exc.details, dict):
        code = str(exc.details.get("code") or default_code)
    return {
        "error_code": code,
        "path": path,
        "message": getattr(exc, "message", str(exc)),
        "severity": "ERROR",
        "suggested_correction": suggestion,
    }


def validate_proposed_dashboard_configuration(
    db: Session,
    actor: ActorIdentity,
    settings: Settings,
    storage: StorageBackend,
    *,
    dashboard: Dashboard,
    widgets: list[DashboardWidget],
    patch: DashboardConfigurationPatchRequest,
    strict_raise: bool = False,
) -> SimulatedDashboardState:
    """Validate an atomic proposed configuration patch without writing to the database."""
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    sim_name = patch.name if patch.name is not None else dashboard.name
    sim_desc = patch.description if patch.description is not None else dashboard.description
    sim_meta = patch.metadata if patch.metadata is not None else dict(dashboard.metadata_json or {})

    # 1. Theme validation
    sim_theme = dict(dashboard.theme_config or {})
    if patch.theme_config is not None:
        try:
            sim_theme = validate_and_normalize_theme(patch.theme_config, settings)
        except ValidationError as exc:
            if strict_raise:
                raise
            errors.append(
                _issue_from_exc(
                    exc,
                    default_code="INVALID_THEME_CONFIGURATION",
                    path="theme_config",
                    suggestion="Use valid #RRGGBB hex colors, allowlisted fonts, or a preset.",
                )
            )
    else:
        sim_theme = validate_and_normalize_theme(sim_theme, settings)

    # 2. Layout configuration parsing
    sim_layout_dict = dict(dashboard.layout_config or {})
    if patch.layout_config is not None:
        try:
            parsed_layout = LayoutGridConfig.model_validate(patch.layout_config)
            sim_layout_dict = parsed_layout.model_dump(mode="json")
        except Exception as exc:
            if strict_raise:
                raise ValidationError(
                    f"Invalid dashboard layout_config: {exc}",
                    details={"code": "INVALID_RESPONSIVE_LAYOUT"},
                ) from exc
            errors.append(
                _issue_from_exc(
                    exc,
                    default_code="INVALID_RESPONSIVE_LAYOUT",
                    path="layout_config",
                    suggestion=(
                        "Provide valid integer breakpoint columns (lg:4-24, md:4-12, sm:1-6)."
                    ),
                )
            )
    else:
        sim_layout_dict = LayoutGridConfig.model_validate(sim_layout_dict).model_dump(mode="json")

    # 3. Apply & validate widget updates cleanly in memory
    sim_widgets = [_widget_to_sim_dict(w) for w in widgets]
    sim_by_id = {w["id"]: w for w in sim_widgets}

    for idx, wu in enumerate(patch.widget_updates):
        target = sim_by_id.get(wu.widget_id)
        if target is None:
            err_msg = f"Widget '{wu.widget_id}' does not belong to dashboard '{dashboard.id}'."
            if strict_raise:
                raise ValidationError(err_msg, details={"code": "INVALID_WIDGET_CONFIGURATION"})
            errors.append(
                {
                    "error_code": "INVALID_WIDGET_CONFIGURATION",
                    "path": f"widget_updates[{idx}].widget_id",
                    "message": err_msg,
                    "severity": "ERROR",
                    "suggested_correction": "Verify widget belongs to the target dashboard.",
                }
            )
            continue

        new_w_type = wu.widget_type or target["widget_type"]
        new_c_type = wu.chart_type if "chart_type" in wu.model_fields_set else target["chart_type"]
        if isinstance(new_w_type, str):
            new_w_type = WidgetType(new_w_type)
        if isinstance(new_c_type, str):
            new_c_type = ChartType(new_c_type)

        if wu.data_source is not None:
            try:
                new_source = WidgetSourceSpec.model_validate(wu.data_source)
            except Exception as exc:
                if strict_raise:
                    raise ValidationError(
                        f"Invalid widget data_source: {exc}",
                        details={"code": "INCOMPATIBLE_DATA_SOURCE"},
                    ) from exc
                errors.append(
                    _issue_from_exc(
                        exc,
                        default_code="INCOMPATIBLE_DATA_SOURCE",
                        path=f"widget_updates[{idx}].data_source",
                    )
                )
                continue
        else:
            new_source = WidgetSourceSpec(
                dataset_id=target["dataset_id"],
                dataset_version_id=target["dataset_version_id"],
                cleaning_run_id=target["cleaning_run_id"],
                allowed_filter_columns=list(
                    (target["data_source_config"] or {}).get("allowed_filter_columns", [])
                ),
            )

        new_cfg = wu.configuration if wu.configuration is not None else target["configuration"]
        new_disp = (
            wu.display_options if wu.display_options is not None else target["display_options"]
        )

        try:
            validated_w = validate_widget_definition(
                db,
                actor,
                settings,
                storage,
                project_id=dashboard.project_id,
                workspace_id=dashboard.workspace_id,
                widget_type=new_w_type,
                chart_type=new_c_type,
                data_source=new_source,
                configuration=new_cfg,
                display_options=new_disp,
            )
            target["widget_type"] = validated_w.widget_type
            target["chart_type"] = validated_w.chart_type
            target["dataset_id"] = new_source.dataset_id
            target["dataset_version_id"] = new_source.dataset_version_id
            target["cleaning_run_id"] = new_source.cleaning_run_id
            target["expected_source_checksum"] = validated_w.expected_source_checksum
            target["configuration"] = validated_w.configuration
            target["data_source_config"] = validated_w.data_source_config
            target["display_options"] = validated_w.display_options
        except (ValidationError, ConflictError, AppError) as exc:
            if strict_raise:
                raise
            errors.append(
                _issue_from_exc(
                    exc,
                    default_code="INVALID_WIDGET_CONFIGURATION",
                    path=f"widget_updates[{idx}]",
                    suggestion="Check column types, chart options, and dataset version status.",
                )
            )

        if wu.title is not None:
            target["title"] = " ".join(wu.title.strip().split())
        if wu.description is not None:
            target["description"] = wu.description
        if wu.position_x is not None:
            target["position_x"] = wu.position_x
        if wu.position_y is not None:
            target["position_y"] = wu.position_y
        if wu.width is not None:
            target["width"] = wu.width
        if wu.height is not None:
            target["height"] = wu.height
        if wu.display_order is not None:
            target["display_order"] = wu.display_order
        if wu.is_visible is not None:
            target["is_visible"] = wu.is_visible

    # 4. Responsive layout check across lg, md, sm
    layout_validation: dict[str, Any] | None = None
    try:
        boxes = [
            LayoutBox(
                key=str(w["id"]),
                widget_type=w["widget_type"]
                if isinstance(w["widget_type"], WidgetType)
                else WidgetType(w["widget_type"]),
                chart_type=w["chart_type"]
                if (w["chart_type"] is None or isinstance(w["chart_type"], ChartType))
                else ChartType(w["chart_type"]),
                position_x=int(w["position_x"]),
                position_y=int(w["position_y"]),
                width=int(w["width"]),
                height=int(w["height"]),
                display_order=int(w["display_order"]),
                is_visible=bool(w["is_visible"]),
            )
            for w in sim_widgets
        ]
        per_widget_overrides = {
            str(w["id"]): (w.get("display_options") or {}).get("responsive") or {}
            for w in sim_widgets
        }
        layout_validation = validate_responsive_layout(
            boxes,
            sim_layout_dict,
            per_widget_overrides=per_widget_overrides,
            normalize_missing=True,
        )
    except ValidationError as exc:
        if strict_raise:
            raise
        errors.append(
            _issue_from_exc(
                exc,
                default_code="INVALID_RESPONSIVE_LAYOUT",
                path="layout_config",
                suggestion="Adjust overlapping or out-of-bounds widget grid coordinates.",
            )
        )

    # 5. Filters & compatibility
    raw_filters = (
        patch.default_filters
        if patch.default_filters is not None
        else list(dashboard.default_filters or [])
    )
    sim_filters: list[dict[str, Any]] = list(raw_filters)
    filter_compat: list[dict[str, Any]] = []
    try:
        filter_specs = [DashboardFilterSpec.model_validate(item) for item in raw_filters]
        sim_filters, filter_compat, f_warns = validate_dashboard_filters(
            db,
            actor,
            storage,
            workspace_id=dashboard.workspace_id,
            project_id=dashboard.project_id,
            filters=filter_specs,
            settings=settings,
            widgets=sim_widgets,
        )
        for fw in f_warns:
            warnings.append(
                {
                    "error_code": "FILTER_COMPATIBILITY_WARNING",
                    "path": "default_filters",
                    "message": fw,
                    "severity": "WARNING",
                    "suggested_correction": None,
                }
            )
    except Exception as exc:
        if strict_raise:
            if isinstance(exc, AppError):
                raise
            raise ValidationError(
                f"Invalid dashboard filters: {exc}",
                details={"code": "INVALID_FILTER_MAPPING"},
            ) from exc
        errors.append(
            _issue_from_exc(
                exc,
                default_code="INVALID_FILTER_MAPPING",
                path="default_filters",
                suggestion="Verify dataset mappings, column types, operators, and target widgets.",
            )
        )

    # 6. Widget Interactions (graph & type checks)
    raw_interactions = (
        [i.model_dump(mode="json") for i in patch.interactions]
        if patch.interactions is not None
        else extract_interactions_from_widgets(sim_widgets)
    )
    sim_interactions: list[dict[str, Any]] = list(raw_interactions)
    interaction_validation: dict[str, Any] | None = None
    try:
        parsed_interactions = [
            WidgetInteractionSpec.model_validate(item) for item in raw_interactions
        ]
        interaction_validation = validate_dashboard_interactions(
            db,
            actor,
            storage,
            settings,
            widgets=sim_widgets,
            interactions=parsed_interactions,
            default_filters=sim_filters,
        )
        sim_interactions = [item.model_dump(mode="json") for item in parsed_interactions]
    except Exception as exc:
        if strict_raise:
            if isinstance(exc, AppError):
                raise
            raise ValidationError(
                f"Invalid widget interactions: {exc}",
                details={"code": "INVALID_WIDGET_INTERACTION"},
            ) from exc
        errors.append(
            _issue_from_exc(
                exc,
                default_code="INVALID_WIDGET_INTERACTION",
                path="interactions",
                suggestion=(
                    "Ensure acyclic source->target widgets, compatible columns, and depth bounds."
                ),
            )
        )

    return SimulatedDashboardState(
        name=sim_name,
        description=sim_desc,
        layout_config=sim_layout_dict,
        theme_config=sim_theme,
        default_filters=sim_filters,
        metadata=sim_meta,
        widgets=sim_widgets,
        interactions=sim_interactions,
        layout_validation=layout_validation,
        filter_compatibility=filter_compat,
        interaction_validation=interaction_validation,
        errors=errors,
        warnings=warnings,
    )
