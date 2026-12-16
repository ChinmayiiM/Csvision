"""Dashboard lifecycle, draft/published revision management, and preview orchestration."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.models.dashboard import Dashboard
from app.models.dashboard_revision import DashboardRevision
from app.models.dashboard_widget import DashboardWidget
from app.models.enums import DashboardStatus, ProjectRole
from app.repositories.dashboard_repository import DashboardRepository
from app.schemas.analytics import FilterGroup
from app.schemas.dashboard import (
    DashboardCreateRequest,
    DashboardDuplicateRequest,
    DashboardGenerateRequest,
    DashboardPreviewRequest,
    DashboardPublishRequest,
    DashboardRecommendRequest,
    DashboardReorderRequest,
    DashboardUpdateRequest,
    DashboardWidgetCreateRequest,
    DashboardWidgetUpdateRequest,
    LayoutGridConfig,
    WidgetSourceSpec,
)
from app.schemas.dashboard_customization import (
    DashboardConfigurationPatchRequest,
    DashboardInteractionsUpdateRequest,
    DashboardLayoutUpdateRequest,
    DashboardThemeConfig,
    ThemePresetApplyRequest,
    WidgetInteractionExecuteRequest,
    WidgetInteractionSpec,
)
from app.services.dashboard_data_service import execute_widget_data
from app.services.dashboard_interaction_service import (
    apply_interactions_to_widgets,
    execute_widget_interaction,
    extract_interactions_from_widgets,
    validate_dashboard_interactions,
)
from app.services.dashboard_layout_service import (
    LayoutBox,
    compute_responsive_layout,
    validate_responsive_layout,
)
from app.services.dashboard_recommender import recommend_dashboard_widgets
from app.services.dashboard_theme_service import (
    build_theme_from_preset,
    validate_and_normalize_theme,
)
from app.services.dashboard_validation_service import validate_proposed_dashboard_configuration
from app.services.permission_service import ActorIdentity, ProjectAccessContext, ProjectPermission
from app.services.scoping_service import resolve_project_access
from app.services.widget_validation_service import (
    validate_dashboard_default_filters,
    validate_dashboard_filters,
    validate_widget_definition,
)
from app.storage.base import StorageBackend


def _normalize_dashboard_name(name: str) -> tuple[str, str]:
    cleaned = " ".join(name.strip().split())
    if len(cleaned) < 2:
        raise ValidationError(
            "Dashboard name must contain at least 2 non-whitespace characters.",
            details={"code": "INVALID_DASHBOARD_NAME", "field": "name"},
        )
    return cleaned, cleaned.lower()


def _check_expected_version(dashboard: Dashboard, expected_version: int | None) -> None:
    if expected_version is not None and dashboard.version_number != expected_version:
        raise ConflictError(
            "Dashboard was modified concurrently; refresh to obtain the latest version_number.",
            details={
                "code": "OPTIMISTIC_LOCK_CONFLICT",
                "expected_version": expected_version,
                "current_version": dashboard.version_number,
            },
        )


def _bump_dashboard_version_atomic(
    db: Session,
    dashboard: Dashboard,
    *,
    updated_by: uuid.UUID,
) -> int:
    """Atomically bump dashboard version_number via DB-level CAS to prevent lost updates."""
    prev_version = int(dashboard.version_number)
    new_version = prev_version + 1
    try:
        cas = db.execute(
            update(Dashboard)
            .where(
                Dashboard.id == dashboard.id,
                Dashboard.version_number == prev_version,
            )
            .values(version_number=new_version)
        )
    except (IntegrityError, OperationalError) as exc:
        db.rollback()
        raise ConflictError(
            "Dashboard was modified concurrently; refresh to obtain the latest version_number.",
            details={"code": "OPTIMISTIC_LOCK_CONFLICT"},
        ) from exc
    if cas.rowcount != 1:
        db.rollback()
        raise ConflictError(
            "Dashboard was modified concurrently; refresh to obtain the latest version_number.",
            details={"code": "OPTIMISTIC_LOCK_CONFLICT"},
        )
    dashboard.version_number = new_version
    dashboard.updated_by = updated_by
    return new_version


def _commit_dashboard_transaction(db: Session) -> None:
    try:
        db.commit()
    except (IntegrityError, OperationalError) as exc:
        db.rollback()
        raise ConflictError(
            "Dashboard was modified concurrently; refresh to obtain the latest version_number.",
            details={"code": "OPTIMISTIC_LOCK_CONFLICT"},
        ) from exc


def _ensure_not_archived(dashboard: Dashboard) -> None:
    if dashboard.status == DashboardStatus.ARCHIVED:
        raise ConflictError(
            "Archived dashboards cannot be modified or published.",
            details={"code": "DASHBOARD_ARCHIVED"},
        )


def _snapshot_widget_dict(w: DashboardWidget) -> dict[str, Any]:
    return {
        "id": str(w.id),
        "workspace_id": str(w.workspace_id),
        "project_id": str(w.project_id),
        "dashboard_id": str(w.dashboard_id),
        "dataset_id": str(w.dataset_id) if w.dataset_id else None,
        "dataset_version_id": str(w.dataset_version_id) if w.dataset_version_id else None,
        "cleaning_run_id": str(w.cleaning_run_id) if w.cleaning_run_id else None,
        "expected_source_checksum": w.expected_source_checksum,
        "title": w.title,
        "description": w.description,
        "widget_type": w.widget_type.value,
        "chart_type": w.chart_type.value if w.chart_type else None,
        "position_x": w.position_x,
        "position_y": w.position_y,
        "width": w.width,
        "height": w.height,
        "display_order": w.display_order,
        "configuration": w.configuration,
        "data_source_config": w.data_source_config,
        "display_options": w.display_options,
        "is_visible": w.is_visible,
        "created_at": w.created_at.isoformat() if w.created_at else None,
        "updated_at": w.updated_at.isoformat() if w.updated_at else None,
    }


def _enrich_widget_dict(
    w_dict: dict[str, Any],
    *,
    desktop_columns: int = 12,
    layout_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from app.models.enums import ChartType, WidgetType

    w_type = WidgetType(w_dict["widget_type"])
    c_type = ChartType(w_dict["chart_type"]) if w_dict.get("chart_type") else None
    box = LayoutBox(
        key=str(w_dict["id"]),
        widget_type=w_type,
        chart_type=c_type,
        position_x=int(w_dict["position_x"]),
        position_y=int(w_dict["position_y"]),
        width=int(w_dict["width"]),
        height=int(w_dict["height"]),
        display_order=int(w_dict["display_order"]),
        is_visible=bool(w_dict["is_visible"]),
    )
    computed = compute_responsive_layout(box, desktop_columns=desktop_columns)
    bp_cfg = (layout_config or {}).get("breakpoints") or {}
    if bp_cfg:
        for bp in ("lg", "md", "sm"):
            if bp in bp_cfg and "columns" in bp_cfg[bp]:
                computed[bp]["columns"] = int(bp_cfg[bp]["columns"])
    overrides = (w_dict.get("display_options") or {}).get("responsive") or {}
    for bp in ("lg", "md", "sm"):
        if bp in overrides and isinstance(overrides[bp], dict):
            computed[bp].update(overrides[bp])
    out = dict(w_dict)
    out["responsive_layout"] = computed
    return out


def _create_revision_record(
    db: Session,
    dashboard: Dashboard,
    widgets: list[DashboardWidget],
    *,
    actor_id: uuid.UUID,
    change_summary: str,
    is_published_snapshot: bool = False,
    published_at: datetime | None = None,
) -> DashboardRevision:
    next_rev = DashboardRepository.get_latest_revision_number(db, dashboard.id) + 1
    revision = DashboardRevision(
        id=uuid.uuid4(),
        workspace_id=dashboard.workspace_id,
        project_id=dashboard.project_id,
        dashboard_id=dashboard.id,
        revision_number=next_rev,
        change_summary=change_summary[:255],
        is_published_snapshot=is_published_snapshot,
        dashboard_name=dashboard.name,
        dashboard_description=dashboard.description,
        layout_config=dict(dashboard.layout_config or {}),
        theme_config=dict(dashboard.theme_config or {}),
        default_filters=list(dashboard.default_filters or []),
        widgets_snapshot=[_snapshot_widget_dict(w) for w in widgets],
        created_by=actor_id,
        published_at=published_at,
    )
    return DashboardRepository.create_revision(db, revision)


def _validate_all_widget_layouts(
    widgets: list[DashboardWidget],
    layout_config: dict[str, Any],
) -> dict[str, Any]:
    grid_cfg = LayoutGridConfig.model_validate(layout_config or {})
    boxes = [
        LayoutBox(
            key=str(w.id),
            widget_type=w.widget_type,
            chart_type=w.chart_type,
            position_x=w.position_x,
            position_y=w.position_y,
            width=w.width,
            height=w.height,
            display_order=w.display_order,
            is_visible=w.is_visible,
        )
        for w in widgets
    ]
    per_widget_overrides = {
        str(w.id): (w.display_options or {}).get("responsive") or {} for w in widgets
    }
    return validate_responsive_layout(
        boxes,
        grid_cfg,
        per_widget_overrides=per_widget_overrides,
        normalize_missing=True,
    )


def _resolve_dashboard_access(
    db: Session,
    actor: ActorIdentity,
    dashboard_id: uuid.UUID,
    permission: ProjectPermission,
    *,
    for_update: bool = False,
    include_widgets: bool = False,
) -> tuple[Dashboard, ProjectAccessContext]:
    dashboard = DashboardRepository.get_dashboard_by_id(
        db,
        dashboard_id,
        for_update=for_update,
        include_widgets=include_widgets,
    )
    if dashboard is None:
        raise NotFoundError("Dashboard not found.")

    context = resolve_project_access(
        db,
        actor,
        dashboard.project_id,
        expected_workspace_id=dashboard.workspace_id,
        permission=permission,
    )
    return dashboard, context


class DashboardService:
    """Service layer orchestrating dashboard generation, CRUD, revisions, publication & data."""

    @staticmethod
    def recommend(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        project_id: uuid.UUID,
        request: DashboardRecommendRequest,
    ) -> dict[str, Any]:
        resolve_project_access(
            db,
            actor,
            project_id,
            permission=ProjectPermission.CREATE_CUSTOMIZE_DASHBOARD,
        )
        return recommend_dashboard_widgets(
            db,
            actor,
            settings,
            storage,
            project_id=project_id,
            request=request,
        )

    @staticmethod
    def preview_dashboard(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        project_id: uuid.UUID,
        request: DashboardPreviewRequest,
    ) -> dict[str, Any]:
        """Validate layout, widgets, and compute bounded preview data without persisting."""
        ctx = resolve_project_access(
            db,
            actor,
            project_id,
            permission=ProjectPermission.CREATE_CUSTOMIZE_DASHBOARD,
        )
        if len(request.widgets) > settings.DASHBOARD_MAX_WIDGETS:
            raise ValidationError(
                f"Dashboard preview cannot exceed {settings.DASHBOARD_MAX_WIDGETS} widgets.",
                details={"code": "TOO_MANY_WIDGETS"},
            )

        clean_name, _ = _normalize_dashboard_name(request.name)
        layout_cfg = request.layout_config
        theme_clean = validate_and_normalize_theme(request.theme_config, settings)
        default_filters_clean = validate_dashboard_default_filters(
            db,
            ctx.workspace.id,
            ctx.project.id,
            request.default_filters,
            settings,
            actor=actor,
            storage=storage,
        )

        widget_validations: list[dict[str, Any]] = []
        layout_boxes: list[LayoutBox] = []
        per_widget_overrides: dict[str, dict[str, Any]] = {}
        validated_pairs: list[tuple[DashboardWidgetCreateRequest, Any]] = []
        warnings: list[str] = []

        for idx, w_req in enumerate(request.widgets):
            w_title, _ = _normalize_dashboard_name(w_req.title)
            validated = validate_widget_definition(
                db,
                actor,
                settings,
                storage,
                project_id=ctx.project.id,
                workspace_id=ctx.workspace.id,
                widget_type=w_req.widget_type,
                chart_type=w_req.chart_type,
                data_source=w_req.data_source,
                configuration=w_req.configuration,
                display_options=w_req.display_options,
            )
            box_key = f"widget_{idx}:{w_title}"
            validated_pairs.append((w_req, validated))
            if validated.display_options.get("responsive"):
                per_widget_overrides[box_key] = validated.display_options["responsive"]
            layout_boxes.append(
                LayoutBox(
                    key=box_key,
                    widget_type=validated.widget_type,
                    chart_type=validated.chart_type,
                    position_x=w_req.position_x,
                    position_y=w_req.position_y,
                    width=w_req.width,
                    height=w_req.height,
                    display_order=w_req.display_order,
                    is_visible=w_req.is_visible,
                )
            )
            widget_validations.append(
                {"index": idx, "title": w_title, "valid": True, "is_visible": w_req.is_visible}
            )

        layout_validation = validate_responsive_layout(
            layout_boxes,
            layout_cfg,
            per_widget_overrides=per_widget_overrides,
            normalize_missing=True,
        )

        widget_previews: list[dict[str, Any]] = []
        for w_req, validated in validated_pairs:
            if not w_req.is_visible:
                warnings.append(
                    f"Skipped analytics preview execution for hidden widget '{w_req.title}'."
                )
                continue
            preview_data = execute_widget_data(
                db,
                actor,
                settings,
                storage,
                dashboard_id=None,
                widget_id=None,
                project_id=ctx.project.id,
                workspace_id=ctx.workspace.id,
                title=w_req.title,
                widget_type=validated.widget_type,
                chart_type=validated.chart_type,
                dataset_id=w_req.data_source.dataset_id,
                dataset_version_id=w_req.data_source.dataset_version_id,
                cleaning_run_id=w_req.data_source.cleaning_run_id,
                expected_source_checksum=validated.expected_source_checksum,
                configuration=validated.configuration,
                data_source_config=validated.data_source_config,
                dashboard_default_filters=default_filters_clean,
                use_cache=False,
            )
            widget_previews.append(preview_data)

        return {
            "validated_config": {
                "name": clean_name,
                "description": request.description,
                "layout_config": layout_cfg.model_dump(mode="json"),
                "theme_config": theme_clean,
                "default_filters": default_filters_clean,
                "widget_count": len(validated_pairs),
            },
            "layout_validation": layout_validation,
            "widget_validations": widget_validations,
            "widget_previews": widget_previews,
            "warnings": warnings,
            "safe_to_save": True,
        }

    @staticmethod
    def generate_dashboard(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        project_id: uuid.UUID,
        request: DashboardGenerateRequest,
    ) -> dict[str, Any]:
        """Automatically generate and persist a DRAFT dashboard from a dataset source."""
        ctx = resolve_project_access(
            db,
            actor,
            project_id,
            permission=ProjectPermission.CREATE_CUSTOMIZE_DASHBOARD,
        )
        clean_name, name_norm = _normalize_dashboard_name(request.name)
        if DashboardRepository.get_active_by_normalized_name(
            db, project_id=ctx.project.id, name_normalized=name_norm
        ):
            raise ConflictError(
                f"An active dashboard named '{clean_name}' already exists in this project.",
                details={"code": "DUPLICATE_DASHBOARD_NAME"},
            )

        rec_res = recommend_dashboard_widgets(
            db,
            actor,
            settings,
            storage,
            project_id=project_id,
            request=DashboardRecommendRequest(
                dataset_id=request.dataset_id,
                dataset_version_id=request.dataset_version_id,
                cleaning_run_id=request.cleaning_run_id,
                preferred_sections=request.preferred_sections,
                max_widgets=min(request.max_widgets, settings.DASHBOARD_MAX_WIDGETS),
            ),
            layout_config=request.layout_preferences,
        )
        if not rec_res["can_generate"] or not rec_res["recommendations"]:
            raise ValidationError(
                "Unable to generate dashboard: source dataset has no usable analytical columns "
                "or rows.",
                details={"code": "NO_USABLE_WIDGETS", "warnings": rec_res["warnings"]},
            )

        dashboard_id = uuid.uuid4()
        dashboard = Dashboard(
            id=dashboard_id,
            workspace_id=ctx.workspace.id,
            project_id=ctx.project.id,
            name=clean_name,
            description=request.description,
            status=DashboardStatus.DRAFT,
            visibility="project_members",
            version_number=1,
            layout_config=request.layout_preferences.model_dump(mode="json"),
            theme_config=build_theme_from_preset("minimal", mode="light"),
            default_filters=[],
            metadata_json={
                "generated_from": {
                    "dataset_id": str(request.dataset_id),
                    "dataset_version_id": str(request.dataset_version_id),
                    "cleaning_run_id": str(request.cleaning_run_id)
                    if request.cleaning_run_id
                    else None,
                    "source_kind": rec_res["source_kind"],
                    "source_checksum_sha256": rec_res["source_checksum_sha256"],
                },
                "sections_generated": rec_res["sections_available"],
            },
            created_by=actor.user_id,
            updated_by=actor.user_id,
        )

        widgets: list[DashboardWidget] = []
        for rec in rec_res["recommendations"]:
            ds_spec = WidgetSourceSpec.model_validate(rec["data_source"])
            validated = validate_widget_definition(
                db,
                actor,
                settings,
                storage,
                project_id=ctx.project.id,
                workspace_id=ctx.workspace.id,
                widget_type=rec["widget_type"],
                chart_type=rec["chart_type"],
                data_source=ds_spec,
                configuration=rec["configuration"],
                display_options=rec.get("display_options"),
            )
            widgets.append(
                DashboardWidget(
                    id=uuid.uuid4(),
                    workspace_id=ctx.workspace.id,
                    project_id=ctx.project.id,
                    dashboard_id=dashboard_id,
                    dataset_id=ds_spec.dataset_id,
                    dataset_version_id=ds_spec.dataset_version_id,
                    cleaning_run_id=ds_spec.cleaning_run_id,
                    expected_source_checksum=validated.expected_source_checksum,
                    title=rec["title"],
                    description=rec["description"],
                    widget_type=validated.widget_type,
                    chart_type=validated.chart_type,
                    position_x=rec["position_x"],
                    position_y=rec["position_y"],
                    width=rec["width"],
                    height=rec["height"],
                    display_order=rec["display_order"],
                    configuration=validated.configuration,
                    data_source_config=validated.data_source_config,
                    display_options=validated.display_options,
                    is_visible=True,
                )
            )

        _validate_all_widget_layouts(widgets, dashboard.layout_config)

        try:
            DashboardRepository.create_dashboard(db, dashboard)
            DashboardRepository.create_widgets(db, widgets)
            _create_revision_record(
                db,
                dashboard,
                widgets,
                actor_id=actor.user_id,
                change_summary="Initial automatically generated dashboard draft",
            )
            db.commit()
            db.refresh(dashboard)
        except IntegrityError as exc:
            db.rollback()
            raise ConflictError(
                f"An active dashboard named '{clean_name}' already exists in this project.",
                details={"code": "DUPLICATE_DASHBOARD_NAME"},
            ) from exc

        gen_summary = {
            "widget_count": len(widgets),
            "sections_available": rec_res["sections_available"],
            "warnings": rec_res["warnings"],
            "source_kind": rec_res["source_kind"],
            "source_checksum_sha256": rec_res["source_checksum_sha256"],
        }
        return DashboardService._format_dashboard_detail(
            dashboard,
            widgets,
            serving_snapshot="draft",
            generation_summary=gen_summary,
        )

    @staticmethod
    def create_dashboard(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        project_id: uuid.UUID,
        request: DashboardCreateRequest,
    ) -> dict[str, Any]:
        ctx = resolve_project_access(
            db,
            actor,
            project_id,
            permission=ProjectPermission.CREATE_CUSTOMIZE_DASHBOARD,
        )
        if len(request.widgets) > settings.DASHBOARD_MAX_WIDGETS:
            raise ValidationError(
                f"Dashboard cannot exceed {settings.DASHBOARD_MAX_WIDGETS} widgets.",
                details={"code": "TOO_MANY_WIDGETS"},
            )

        clean_name, name_norm = _normalize_dashboard_name(request.name)
        if DashboardRepository.get_active_by_normalized_name(
            db, project_id=ctx.project.id, name_normalized=name_norm
        ):
            raise ConflictError(
                f"An active dashboard named '{clean_name}' already exists in this project.",
                details={"code": "DUPLICATE_DASHBOARD_NAME"},
            )

        theme_clean = validate_and_normalize_theme(request.theme_config, settings)
        default_filters_clean = validate_dashboard_default_filters(
            db,
            ctx.workspace.id,
            ctx.project.id,
            request.default_filters,
            settings,
            actor=actor,
            storage=storage,
        )

        dashboard_id = uuid.uuid4()
        dashboard = Dashboard(
            id=dashboard_id,
            workspace_id=ctx.workspace.id,
            project_id=ctx.project.id,
            name=clean_name,
            description=request.description,
            status=DashboardStatus.DRAFT,
            visibility="project_members",
            version_number=1,
            layout_config=request.layout_config.model_dump(mode="json"),
            theme_config=theme_clean,
            default_filters=default_filters_clean,
            metadata_json=request.metadata,
            created_by=actor.user_id,
            updated_by=actor.user_id,
        )

        widgets: list[DashboardWidget] = []
        for idx, w_req in enumerate(request.widgets):
            validated = validate_widget_definition(
                db,
                actor,
                settings,
                storage,
                project_id=ctx.project.id,
                workspace_id=ctx.workspace.id,
                widget_type=w_req.widget_type,
                chart_type=w_req.chart_type,
                data_source=w_req.data_source,
                configuration=w_req.configuration,
                display_options=w_req.display_options,
            )
            widgets.append(
                DashboardWidget(
                    id=uuid.uuid4(),
                    workspace_id=ctx.workspace.id,
                    project_id=ctx.project.id,
                    dashboard_id=dashboard_id,
                    dataset_id=w_req.data_source.dataset_id,
                    dataset_version_id=w_req.data_source.dataset_version_id,
                    cleaning_run_id=w_req.data_source.cleaning_run_id,
                    expected_source_checksum=validated.expected_source_checksum,
                    title=w_req.title,
                    description=w_req.description,
                    widget_type=validated.widget_type,
                    chart_type=validated.chart_type,
                    position_x=w_req.position_x,
                    position_y=w_req.position_y,
                    width=w_req.width,
                    height=w_req.height,
                    display_order=w_req.display_order or idx,
                    configuration=validated.configuration,
                    data_source_config=validated.data_source_config,
                    display_options=validated.display_options,
                    is_visible=w_req.is_visible,
                )
            )

        _validate_all_widget_layouts(widgets, dashboard.layout_config)

        try:
            DashboardRepository.create_dashboard(db, dashboard)
            DashboardRepository.create_widgets(db, widgets)
            _create_revision_record(
                db,
                dashboard,
                widgets,
                actor_id=actor.user_id,
                change_summary="Initial dashboard draft created",
            )
            db.commit()
            db.refresh(dashboard)
        except IntegrityError as exc:
            db.rollback()
            raise ConflictError(
                f"An active dashboard named '{clean_name}' already exists in this project.",
                details={"code": "DUPLICATE_DASHBOARD_NAME"},
            ) from exc

        return DashboardService._format_dashboard_detail(
            dashboard, widgets, serving_snapshot="draft"
        )

    @staticmethod
    def list_dashboards(
        db: Session,
        actor: ActorIdentity,
        project_id: uuid.UUID,
        *,
        status: DashboardStatus | None = None,
        search: str | None = None,
        sort_by: str = "updated_at",
        sort_order: str = "desc",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Dashboard], int]:
        ctx = resolve_project_access(
            db,
            actor,
            project_id,
            permission=ProjectPermission.VIEW_PUBLISHED_DASHBOARD,
        )
        is_viewer = ctx.effective_project_role == ProjectRole.VIEWER
        return DashboardRepository.list_dashboards(
            db,
            workspace_id=ctx.workspace.id,
            project_id=ctx.project.id,
            status=status,
            published_only=is_viewer,
            search=search,
            sort_by=sort_by,
            sort_order=sort_order,
            limit=limit,
            offset=offset,
        )

    @staticmethod
    def get_dashboard_detail(
        db: Session,
        actor: ActorIdentity,
        dashboard_id: uuid.UUID,
        *,
        snapshot: Literal["auto", "draft", "published"] = "auto",
    ) -> dict[str, Any]:
        dashboard, ctx = _resolve_dashboard_access(
            db,
            actor,
            dashboard_id,
            ProjectPermission.VIEW_PUBLISHED_DASHBOARD,
            include_widgets=True,
        )
        is_viewer = ctx.effective_project_role == ProjectRole.VIEWER

        if is_viewer:
            if snapshot == "draft" or dashboard.status != DashboardStatus.PUBLISHED:
                raise ForbiddenError("Viewers may only access published dashboards.")
            use_published = True
        else:
            use_published = snapshot == "published"

        if use_published:
            if dashboard.published_revision_id is None:
                raise NotFoundError("Dashboard has no published snapshot.")
            rev = DashboardRepository.get_revision_by_id(
                db,
                workspace_id=dashboard.workspace_id,
                project_id=dashboard.project_id,
                dashboard_id=dashboard.id,
                revision_id=dashboard.published_revision_id,
            )
            if rev is None:
                raise NotFoundError("Published dashboard snapshot not found.")
            return DashboardService._format_published_detail(dashboard, rev)

        return DashboardService._format_dashboard_detail(
            dashboard, list(dashboard.widgets), serving_snapshot="draft"
        )

    @staticmethod
    def update_dashboard(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        dashboard_id: uuid.UUID,
        request: DashboardUpdateRequest,
        *,
        storage: StorageBackend | None = None,
    ) -> dict[str, Any]:
        dashboard, _ctx = _resolve_dashboard_access(
            db,
            actor,
            dashboard_id,
            ProjectPermission.CREATE_CUSTOMIZE_DASHBOARD,
            for_update=True,
            include_widgets=True,
        )
        _ensure_not_archived(dashboard)
        _check_expected_version(dashboard, request.expected_version)

        if request.name is not None:
            clean_name, name_norm = _normalize_dashboard_name(request.name)
            dup = DashboardRepository.get_active_by_normalized_name(
                db,
                project_id=dashboard.project_id,
                name_normalized=name_norm,
                exclude_dashboard_id=dashboard.id,
            )
            if dup is not None:
                raise ConflictError(
                    f"An active dashboard named '{clean_name}' already exists in this project.",
                    details={"code": "DUPLICATE_DASHBOARD_NAME"},
                )
            dashboard.name = clean_name

        if request.description is not None:
            dashboard.description = request.description
        if request.layout_config is not None:
            new_layout = request.layout_config.model_dump(mode="json")
            _validate_all_widget_layouts(list(dashboard.widgets), new_layout)
            dashboard.layout_config = new_layout
        if request.theme_config is not None:
            dashboard.theme_config = validate_and_normalize_theme(request.theme_config, settings)
        if request.default_filters is not None:
            dashboard.default_filters = validate_dashboard_default_filters(
                db,
                dashboard.workspace_id,
                dashboard.project_id,
                request.default_filters,
                settings,
                actor=actor,
                storage=storage,
                widgets=list(dashboard.widgets),
            )
        if request.metadata is not None:
            dashboard.metadata_json = request.metadata

        _bump_dashboard_version_atomic(db, dashboard, updated_by=actor.user_id)

        _create_revision_record(
            db,
            dashboard,
            list(dashboard.widgets),
            actor_id=actor.user_id,
            change_summary="Updated dashboard configuration",
        )
        _commit_dashboard_transaction(db)
        db.refresh(dashboard)
        return DashboardService._format_dashboard_detail(
            dashboard, list(dashboard.widgets), serving_snapshot="draft"
        )

    @staticmethod
    def archive_dashboard(
        db: Session,
        actor: ActorIdentity,
        dashboard_id: uuid.UUID,
        *,
        expected_version: int | None = None,
    ) -> Dashboard:
        dashboard, _ctx = _resolve_dashboard_access(
            db,
            actor,
            dashboard_id,
            ProjectPermission.MANAGE_PROJECT_SETTINGS,
            for_update=True,
            include_widgets=True,
        )
        if dashboard.status == DashboardStatus.ARCHIVED:
            raise ConflictError("Dashboard is already archived.")
        _check_expected_version(dashboard, expected_version)

        now = datetime.now(UTC)
        dashboard.status = DashboardStatus.ARCHIVED
        dashboard.archived_at = now
        _bump_dashboard_version_atomic(db, dashboard, updated_by=actor.user_id)

        _create_revision_record(
            db,
            dashboard,
            list(dashboard.widgets),
            actor_id=actor.user_id,
            change_summary="Archived dashboard",
        )
        _commit_dashboard_transaction(db)
        db.refresh(dashboard)
        return dashboard

    @staticmethod
    def duplicate_dashboard(
        db: Session,
        actor: ActorIdentity,
        dashboard_id: uuid.UUID,
        request: DashboardDuplicateRequest,
    ) -> dict[str, Any]:
        source_dash, _ctx = _resolve_dashboard_access(
            db,
            actor,
            dashboard_id,
            ProjectPermission.CREATE_CUSTOMIZE_DASHBOARD,
            include_widgets=True,
        )
        clean_name, name_norm = _normalize_dashboard_name(request.name)
        if DashboardRepository.get_active_by_normalized_name(
            db, project_id=source_dash.project_id, name_normalized=name_norm
        ):
            raise ConflictError(
                f"An active dashboard named '{clean_name}' already exists in this project.",
                details={"code": "DUPLICATE_DASHBOARD_NAME"},
            )

        id_map: dict[str, str] = {str(w.id): str(uuid.uuid4()) for w in source_dash.widgets}
        new_id = uuid.uuid4()
        remapped_filters: list[dict[str, Any]] = []
        for f in source_dash.default_filters or []:
            fc = dict(f)
            if fc.get("target_widget_ids"):
                fc["target_widget_ids"] = [
                    id_map.get(str(wid), str(wid)) for wid in fc["target_widget_ids"]
                ]
            remapped_filters.append(fc)

        new_dash = Dashboard(
            id=new_id,
            workspace_id=source_dash.workspace_id,
            project_id=source_dash.project_id,
            name=clean_name,
            description=request.description
            if request.description is not None
            else source_dash.description,
            status=DashboardStatus.DRAFT,
            visibility="project_members",
            version_number=1,
            layout_config=dict(source_dash.layout_config or {}),
            theme_config=dict(source_dash.theme_config or {}),
            default_filters=remapped_filters,
            metadata_json={
                **dict(source_dash.metadata_json or {}),
                "duplicated_from_dashboard_id": str(source_dash.id),
            },
            created_by=actor.user_id,
            updated_by=actor.user_id,
        )

        copied_widgets: list[DashboardWidget] = []
        for w in source_dash.widgets:
            disp_copy = dict(w.display_options or {})
            if disp_copy.get("interactions"):
                new_ints = []
                for inter in disp_copy["interactions"]:
                    ic = dict(inter)
                    ic["source_widget_id"] = id_map.get(
                        str(ic.get("source_widget_id")), str(ic.get("source_widget_id"))
                    )
                    ic["targets"] = [
                        {
                            **tgt,
                            "target_widget_id": id_map.get(
                                str(tgt.get("target_widget_id")), str(tgt.get("target_widget_id"))
                            ),
                        }
                        for tgt in (ic.get("targets") or [])
                    ]
                    new_ints.append(ic)
                disp_copy["interactions"] = new_ints

            copied_widgets.append(
                DashboardWidget(
                    id=uuid.UUID(id_map[str(w.id)]),
                    workspace_id=source_dash.workspace_id,
                    project_id=source_dash.project_id,
                    dashboard_id=new_id,
                    dataset_id=w.dataset_id,
                    dataset_version_id=w.dataset_version_id,
                    cleaning_run_id=w.cleaning_run_id,
                    expected_source_checksum=w.expected_source_checksum,
                    title=w.title,
                    description=w.description,
                    widget_type=w.widget_type,
                    chart_type=w.chart_type,
                    position_x=w.position_x,
                    position_y=w.position_y,
                    width=w.width,
                    height=w.height,
                    display_order=w.display_order,
                    configuration=dict(w.configuration or {}),
                    data_source_config=dict(w.data_source_config or {}),
                    display_options=disp_copy,
                    is_visible=w.is_visible,
                )
            )

        DashboardRepository.create_dashboard(db, new_dash)
        DashboardRepository.create_widgets(db, copied_widgets)
        _create_revision_record(
            db,
            new_dash,
            copied_widgets,
            actor_id=actor.user_id,
            change_summary=f"Duplicated from dashboard {source_dash.id}",
        )
        db.commit()
        db.refresh(new_dash)
        return DashboardService._format_dashboard_detail(
            new_dash, copied_widgets, serving_snapshot="draft"
        )

    @staticmethod
    def publish_dashboard(
        db: Session,
        actor: ActorIdentity,
        dashboard_id: uuid.UUID,
        request: DashboardPublishRequest,
    ) -> dict[str, Any]:
        dashboard, _ctx = _resolve_dashboard_access(
            db,
            actor,
            dashboard_id,
            ProjectPermission.PUBLISH_DASHBOARD,
            for_update=True,
            include_widgets=True,
        )
        _ensure_not_archived(dashboard)
        _check_expected_version(dashboard, request.expected_version)

        widgets = list(dashboard.widgets)
        if not widgets:
            raise ValidationError(
                "Cannot publish an empty dashboard with zero widgets.",
                details={"code": "EMPTY_DASHBOARD_CANNOT_PUBLISH"},
            )
        _validate_all_widget_layouts(widgets, dashboard.layout_config)

        now = datetime.now(UTC)
        dashboard.status = DashboardStatus.PUBLISHED
        dashboard.published_at = now
        _bump_dashboard_version_atomic(db, dashboard, updated_by=actor.user_id)

        rev = _create_revision_record(
            db,
            dashboard,
            widgets,
            actor_id=actor.user_id,
            change_summary=request.change_summary,
            is_published_snapshot=True,
            published_at=now,
        )
        dashboard.published_revision_id = rev.id
        dashboard.published_revision_number = rev.revision_number
        _commit_dashboard_transaction(db)
        db.refresh(dashboard)
        return DashboardService._format_dashboard_detail(
            dashboard, widgets, serving_snapshot="draft"
        )

    @staticmethod
    def unpublish_dashboard(
        db: Session,
        actor: ActorIdentity,
        dashboard_id: uuid.UUID,
        *,
        expected_version: int | None = None,
    ) -> dict[str, Any]:
        """Return a published dashboard cleanly to DRAFT while preserving revision snapshots."""
        dashboard, _ctx = _resolve_dashboard_access(
            db,
            actor,
            dashboard_id,
            ProjectPermission.PUBLISH_DASHBOARD,
            for_update=True,
            include_widgets=True,
        )
        _ensure_not_archived(dashboard)
        _check_expected_version(dashboard, expected_version)
        if dashboard.status != DashboardStatus.PUBLISHED:
            raise ConflictError("Dashboard is not currently published.")

        dashboard.status = DashboardStatus.DRAFT
        dashboard.published_revision_id = None
        dashboard.published_revision_number = None
        _bump_dashboard_version_atomic(db, dashboard, updated_by=actor.user_id)

        widgets = list(dashboard.widgets)
        _create_revision_record(
            db,
            dashboard,
            widgets,
            actor_id=actor.user_id,
            change_summary="Unpublished dashboard to DRAFT",
        )
        _commit_dashboard_transaction(db)
        db.refresh(dashboard)
        return DashboardService._format_dashboard_detail(
            dashboard, widgets, serving_snapshot="draft"
        )

    @staticmethod
    def add_widget(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dashboard_id: uuid.UUID,
        request: DashboardWidgetCreateRequest,
    ) -> dict[str, Any]:
        dashboard, _ctx = _resolve_dashboard_access(
            db,
            actor,
            dashboard_id,
            ProjectPermission.CREATE_CUSTOMIZE_DASHBOARD,
            for_update=True,
            include_widgets=True,
        )
        _ensure_not_archived(dashboard)
        _check_expected_version(dashboard, request.expected_version)

        current_widgets = list(dashboard.widgets)
        if len(current_widgets) >= settings.DASHBOARD_MAX_WIDGETS:
            raise ValidationError(
                f"Dashboard cannot contain more than {settings.DASHBOARD_MAX_WIDGETS} widgets.",
                details={"code": "TOO_MANY_WIDGETS"},
            )

        validated = validate_widget_definition(
            db,
            actor,
            settings,
            storage,
            project_id=dashboard.project_id,
            workspace_id=dashboard.workspace_id,
            widget_type=request.widget_type,
            chart_type=request.chart_type,
            data_source=request.data_source,
            configuration=request.configuration,
            display_options=request.display_options,
        )

        new_widget = DashboardWidget(
            id=uuid.uuid4(),
            workspace_id=dashboard.workspace_id,
            project_id=dashboard.project_id,
            dashboard_id=dashboard.id,
            dataset_id=request.data_source.dataset_id,
            dataset_version_id=request.data_source.dataset_version_id,
            cleaning_run_id=request.data_source.cleaning_run_id,
            expected_source_checksum=validated.expected_source_checksum,
            title=request.title,
            description=request.description,
            widget_type=validated.widget_type,
            chart_type=validated.chart_type,
            position_x=request.position_x,
            position_y=request.position_y,
            width=request.width,
            height=request.height,
            display_order=request.display_order or len(current_widgets),
            configuration=validated.configuration,
            data_source_config=validated.data_source_config,
            display_options=validated.display_options,
            is_visible=request.is_visible,
        )
        _validate_all_widget_layouts([*current_widgets, new_widget], dashboard.layout_config)
        all_widgets = [*current_widgets, new_widget]
        raw_ints = extract_interactions_from_widgets(all_widgets)
        if raw_ints:
            validate_dashboard_interactions(
                db,
                actor,
                storage,
                settings,
                widgets=all_widgets,
                interactions=[WidgetInteractionSpec.model_validate(i) for i in raw_ints],
                default_filters=list(dashboard.default_filters or []),
            )

        DashboardRepository.create_widgets(db, [new_widget])
        _bump_dashboard_version_atomic(db, dashboard, updated_by=actor.user_id)

        _create_revision_record(
            db,
            dashboard,
            all_widgets,
            actor_id=actor.user_id,
            change_summary=f"Added widget '{new_widget.title}'",
        )
        _commit_dashboard_transaction(db)
        db.refresh(new_widget)
        grid_cols = int((dashboard.layout_config or {}).get("columns", 12))
        return _enrich_widget_dict(
            _snapshot_widget_dict(new_widget),
            desktop_columns=grid_cols,
            layout_config=dashboard.layout_config,
        )

    @staticmethod
    def list_widgets(
        db: Session,
        actor: ActorIdentity,
        dashboard_id: uuid.UUID,
        *,
        snapshot: Literal["auto", "draft", "published"] = "auto",
    ) -> list[dict[str, Any]]:
        detail = DashboardService.get_dashboard_detail(db, actor, dashboard_id, snapshot=snapshot)
        return list(detail["widgets"])

    @staticmethod
    def update_widget(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dashboard_id: uuid.UUID,
        widget_id: uuid.UUID,
        request: DashboardWidgetUpdateRequest,
    ) -> dict[str, Any]:
        dashboard, _ctx = _resolve_dashboard_access(
            db,
            actor,
            dashboard_id,
            ProjectPermission.CREATE_CUSTOMIZE_DASHBOARD,
            for_update=True,
            include_widgets=True,
        )
        _ensure_not_archived(dashboard)
        _check_expected_version(dashboard, request.expected_version)

        target = next((w for w in dashboard.widgets if w.id == widget_id), None)
        if target is None:
            raise NotFoundError("Widget not found on this dashboard.")

        new_w_type = request.widget_type or target.widget_type
        new_c_type = (
            request.chart_type if "chart_type" in request.model_fields_set else target.chart_type
        )
        new_source = request.data_source or WidgetSourceSpec(
            dataset_id=target.dataset_id,
            dataset_version_id=target.dataset_version_id,
            cleaning_run_id=target.cleaning_run_id,
            allowed_filter_columns=list(
                (target.data_source_config or {}).get("allowed_filter_columns", [])
            ),
        )
        new_cfg = (
            request.configuration if request.configuration is not None else target.configuration
        )
        new_disp = (
            request.display_options
            if request.display_options is not None
            else dict(target.display_options or {})
        )

        needs_revalidation = (
            request.widget_type is not None
            or "chart_type" in request.model_fields_set
            or request.data_source is not None
            or request.configuration is not None
            or request.display_options is not None
        )
        if needs_revalidation:
            validated = validate_widget_definition(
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
            target.widget_type = validated.widget_type
            target.chart_type = validated.chart_type
            target.dataset_id = new_source.dataset_id
            target.dataset_version_id = new_source.dataset_version_id
            target.cleaning_run_id = new_source.cleaning_run_id
            target.expected_source_checksum = validated.expected_source_checksum
            target.configuration = validated.configuration
            target.data_source_config = validated.data_source_config
            target.display_options = validated.display_options

        if request.title is not None:
            target.title = request.title
        if request.description is not None:
            target.description = request.description
        if request.position_x is not None:
            target.position_x = request.position_x
        if request.position_y is not None:
            target.position_y = request.position_y
        if request.width is not None:
            target.width = request.width
        if request.height is not None:
            target.height = request.height
        if request.display_order is not None:
            target.display_order = request.display_order
        if request.is_visible is not None:
            target.is_visible = request.is_visible

        _validate_all_widget_layouts(list(dashboard.widgets), dashboard.layout_config)
        raw_ints = extract_interactions_from_widgets(list(dashboard.widgets))
        if raw_ints:
            validate_dashboard_interactions(
                db,
                actor,
                storage,
                settings,
                widgets=list(dashboard.widgets),
                interactions=[WidgetInteractionSpec.model_validate(i) for i in raw_ints],
                default_filters=list(dashboard.default_filters or []),
            )

        _bump_dashboard_version_atomic(db, dashboard, updated_by=actor.user_id)

        _create_revision_record(
            db,
            dashboard,
            list(dashboard.widgets),
            actor_id=actor.user_id,
            change_summary=f"Updated widget '{target.title}'",
        )
        _commit_dashboard_transaction(db)
        db.refresh(target)
        grid_cols = int((dashboard.layout_config or {}).get("columns", 12))
        return _enrich_widget_dict(
            _snapshot_widget_dict(target),
            desktop_columns=grid_cols,
            layout_config=dashboard.layout_config,
        )

    @staticmethod
    def delete_widget(
        db: Session,
        actor: ActorIdentity,
        dashboard_id: uuid.UUID,
        widget_id: uuid.UUID,
        *,
        expected_version: int | None = None,
    ) -> None:
        dashboard, _ctx = _resolve_dashboard_access(
            db,
            actor,
            dashboard_id,
            ProjectPermission.CREATE_CUSTOMIZE_DASHBOARD,
            for_update=True,
            include_widgets=True,
        )
        _ensure_not_archived(dashboard)
        _check_expected_version(dashboard, expected_version)

        target = next((w for w in dashboard.widgets if w.id == widget_id), None)
        if target is None:
            raise NotFoundError("Widget not found on this dashboard.")

        remaining = [w for w in dashboard.widgets if w.id != widget_id]
        wid_str = str(widget_id)
        for rem in remaining:
            disp = dict(rem.display_options or {})
            if disp.get("interactions"):
                updated_ints = []
                for inter in disp["interactions"]:
                    rem_targets = [
                        t
                        for t in (inter.get("targets") or [])
                        if str(t.get("target_widget_id")) != wid_str
                    ]
                    if rem_targets or inter.get("operation") == "reset":
                        updated_ints.append({**inter, "targets": rem_targets})
                if updated_ints:
                    disp["interactions"] = updated_ints
                else:
                    disp.pop("interactions", None)
                rem.display_options = disp

        if dashboard.default_filters:
            cleaned_filters = []
            for df in dashboard.default_filters:
                dfc = dict(df)
                if dfc.get("target_widget_ids") is not None:
                    dfc["target_widget_ids"] = [
                        x for x in dfc["target_widget_ids"] if str(x) != wid_str
                    ]
                cleaned_filters.append(dfc)
            dashboard.default_filters = cleaned_filters

        title = target.title
        DashboardRepository.delete_widget(db, target)

        _bump_dashboard_version_atomic(db, dashboard, updated_by=actor.user_id)
        _create_revision_record(
            db,
            dashboard,
            remaining,
            actor_id=actor.user_id,
            change_summary=f"Removed widget '{title}'",
        )
        _commit_dashboard_transaction(db)

    @staticmethod
    def reorder_widgets(
        db: Session,
        actor: ActorIdentity,
        dashboard_id: uuid.UUID,
        request: DashboardReorderRequest,
    ) -> list[dict[str, Any]]:
        dashboard, _ctx = _resolve_dashboard_access(
            db,
            actor,
            dashboard_id,
            ProjectPermission.CREATE_CUSTOMIZE_DASHBOARD,
            for_update=True,
            include_widgets=True,
        )
        _ensure_not_archived(dashboard)
        _check_expected_version(dashboard, request.expected_version)

        widgets_by_id = {w.id: w for w in dashboard.widgets}
        seen_ids: set[uuid.UUID] = set()
        for item in request.items:
            if item.widget_id in seen_ids:
                raise ValidationError("Duplicate widget_id in reorder payload.")
            seen_ids.add(item.widget_id)
            target = widgets_by_id.get(item.widget_id)
            if target is None:
                raise NotFoundError(f"Widget {item.widget_id} does not belong to this dashboard.")
            target.display_order = item.display_order
            if item.position_x is not None:
                target.position_x = item.position_x
            if item.position_y is not None:
                target.position_y = item.position_y
            if item.width is not None:
                target.width = item.width
            if item.height is not None:
                target.height = item.height
            disp = dict(target.display_options or {})
            if isinstance(disp.get("responsive"), dict) and "lg" in disp["responsive"]:
                disp["responsive"] = {
                    **disp["responsive"],
                    "lg": {
                        "x": target.position_x,
                        "y": target.position_y,
                        "w": target.width,
                        "h": target.height,
                        "hidden": not target.is_visible,
                    },
                }
                target.display_options = disp

        ordered_widgets = sorted(
            dashboard.widgets,
            key=lambda w: (w.display_order, w.created_at),
        )
        _validate_all_widget_layouts(ordered_widgets, dashboard.layout_config)

        _bump_dashboard_version_atomic(db, dashboard, updated_by=actor.user_id)
        _create_revision_record(
            db,
            dashboard,
            ordered_widgets,
            actor_id=actor.user_id,
            change_summary="Reordered / repositioned dashboard widgets",
        )
        _commit_dashboard_transaction(db)
        grid_cols = int((dashboard.layout_config or {}).get("columns", 12))
        return [
            _enrich_widget_dict(
                _snapshot_widget_dict(w),
                desktop_columns=grid_cols,
                layout_config=dashboard.layout_config,
            )
            for w in ordered_widgets
        ]

    @staticmethod
    def list_revisions(
        db: Session,
        actor: ActorIdentity,
        dashboard_id: uuid.UUID,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[DashboardRevision], int]:
        dashboard, ctx = _resolve_dashboard_access(
            db,
            actor,
            dashboard_id,
            ProjectPermission.VIEW_PUBLISHED_DASHBOARD,
        )
        is_viewer = ctx.effective_project_role == ProjectRole.VIEWER
        if is_viewer and dashboard.status != DashboardStatus.PUBLISHED:
            raise ForbiddenError("Viewers may not inspect unpublished dashboard revisions.")
        return DashboardRepository.list_revisions(
            db,
            workspace_id=dashboard.workspace_id,
            project_id=dashboard.project_id,
            dashboard_id=dashboard.id,
            published_only=is_viewer,
            limit=limit,
            offset=offset,
        )

    @staticmethod
    def get_revision(
        db: Session,
        actor: ActorIdentity,
        dashboard_id: uuid.UUID,
        revision_id: uuid.UUID,
    ) -> DashboardRevision:
        dashboard, ctx = _resolve_dashboard_access(
            db,
            actor,
            dashboard_id,
            ProjectPermission.VIEW_PUBLISHED_DASHBOARD,
        )
        rev = DashboardRepository.get_revision_by_id(
            db,
            workspace_id=dashboard.workspace_id,
            project_id=dashboard.project_id,
            dashboard_id=dashboard.id,
            revision_id=revision_id,
        )
        if rev is None:
            raise NotFoundError("Dashboard revision not found.")
        if ctx.effective_project_role == ProjectRole.VIEWER and (
            dashboard.status != DashboardStatus.PUBLISHED or not rev.is_published_snapshot
        ):
            raise ForbiddenError("Viewers may inspect only published dashboard revisions.")
        return rev

    @staticmethod
    def get_widget_data(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dashboard_id: uuid.UUID,
        widget_id: uuid.UUID,
        *,
        snapshot: Literal["auto", "draft", "published"] = "auto",
        filters_json: str | None = None,
        dashboard_filters_json: str | None = None,
        page: int = 1,
        page_size: int | None = None,
    ) -> dict[str, Any]:
        dashboard, ctx = _resolve_dashboard_access(
            db,
            actor,
            dashboard_id,
            ProjectPermission.VIEW_PUBLISHED_DASHBOARD,
            include_widgets=True,
        )
        is_viewer = ctx.effective_project_role == ProjectRole.VIEWER
        if is_viewer and (snapshot == "draft" or dashboard.status != DashboardStatus.PUBLISHED):
            raise ForbiddenError("Viewers may only retrieve widget data from published dashboards.")

        runtime_filter_group: FilterGroup | None = None
        if filters_json:
            try:
                runtime_filter_group = FilterGroup.model_validate_json(filters_json)
            except PydanticValidationError as exc:
                raise ValidationError(
                    f"Invalid runtime filters JSON: {exc.errors()[0]['msg']}",
                    details={"code": "INVALID_RUNTIME_FILTER"},
                ) from exc

        dashboard_overrides: dict[str, Any] = {}
        if dashboard_filters_json:
            try:
                parsed = json.loads(dashboard_filters_json)
                if not isinstance(parsed, dict):
                    raise ValueError("dashboard_filters must be a JSON object mapping filter_id.")
                dashboard_overrides = parsed
            except (json.JSONDecodeError, ValueError) as exc:
                raise ValidationError(
                    f"Invalid dashboard_filters JSON: {exc}",
                    details={"code": "INVALID_DASHBOARD_FILTER_OVERRIDES"},
                ) from exc

        use_published = is_viewer or snapshot == "published"
        if use_published:
            if dashboard.published_revision_id is None:
                raise NotFoundError("Dashboard has no published snapshot.")
            rev = DashboardRepository.get_revision_by_id(
                db,
                workspace_id=dashboard.workspace_id,
                project_id=dashboard.project_id,
                dashboard_id=dashboard.id,
                revision_id=dashboard.published_revision_id,
            )
            if rev is None:
                raise NotFoundError("Published snapshot not found.")
            w_snap = next(
                (w for w in (rev.widgets_snapshot or []) if w.get("id") == str(widget_id)),
                None,
            )
            if w_snap is None:
                raise NotFoundError("Widget not found in published dashboard snapshot.")
            from app.models.enums import ChartType, WidgetType

            return execute_widget_data(
                db,
                actor,
                settings,
                storage,
                dashboard_id=dashboard.id,
                widget_id=widget_id,
                project_id=dashboard.project_id,
                workspace_id=dashboard.workspace_id,
                title=str(w_snap["title"]),
                widget_type=WidgetType(w_snap["widget_type"]),
                chart_type=ChartType(w_snap["chart_type"]) if w_snap.get("chart_type") else None,
                dataset_id=uuid.UUID(w_snap["dataset_id"]) if w_snap.get("dataset_id") else None,
                dataset_version_id=uuid.UUID(w_snap["dataset_version_id"])
                if w_snap.get("dataset_version_id")
                else None,
                cleaning_run_id=uuid.UUID(w_snap["cleaning_run_id"])
                if w_snap.get("cleaning_run_id")
                else None,
                expected_source_checksum=w_snap.get("expected_source_checksum"),
                configuration=dict(w_snap.get("configuration") or {}),
                data_source_config=dict(w_snap.get("data_source_config") or {}),
                dashboard_default_filters=list(rev.default_filters or []),
                dashboard_filter_overrides=dashboard_overrides,
                runtime_filters=runtime_filter_group,
                page=page,
                page_size=page_size,
            )

        target_widget = next((w for w in dashboard.widgets if w.id == widget_id), None)
        if target_widget is None:
            raise NotFoundError("Widget not found on this dashboard.")

        return execute_widget_data(
            db,
            actor,
            settings,
            storage,
            dashboard_id=dashboard.id,
            widget_id=target_widget.id,
            project_id=dashboard.project_id,
            workspace_id=dashboard.workspace_id,
            title=target_widget.title,
            widget_type=target_widget.widget_type,
            chart_type=target_widget.chart_type,
            dataset_id=target_widget.dataset_id,
            dataset_version_id=target_widget.dataset_version_id,
            cleaning_run_id=target_widget.cleaning_run_id,
            expected_source_checksum=target_widget.expected_source_checksum,
            configuration=dict(target_widget.configuration or {}),
            data_source_config=dict(target_widget.data_source_config or {}),
            dashboard_default_filters=list(dashboard.default_filters or []),
            dashboard_filter_overrides=dashboard_overrides,
            runtime_filters=runtime_filter_group,
            page=page,
            page_size=page_size,
        )

    @staticmethod
    def validate_layout(
        db: Session,
        actor: ActorIdentity,
        dashboard_id: uuid.UUID,
        request: DashboardLayoutUpdateRequest,
    ) -> dict[str, Any]:
        """Validate responsive lg/md/sm layout configuration and placements without persisting."""
        dashboard, _ctx = _resolve_dashboard_access(
            db,
            actor,
            dashboard_id,
            ProjectPermission.CREATE_CUSTOMIZE_DASHBOARD,
            include_widgets=True,
        )
        grid_cfg = LayoutGridConfig.model_validate(request.layout_config or {})
        placement_by_id = {p.widget_id: p for p in request.placements}

        boxes: list[LayoutBox] = []
        overrides: dict[str, dict[str, Any]] = {}
        for w in dashboard.widgets:
            p = placement_by_id.get(w.id)
            px = p.position_x if (p and p.position_x is not None) else w.position_x
            py = p.position_y if (p and p.position_y is not None) else w.position_y
            pw = p.width if (p and p.width is not None) else w.width
            ph = p.height if (p and p.height is not None) else w.height
            order = p.display_order if p is not None else w.display_order
            vis = p.is_visible if (p and p.is_visible is not None) else w.is_visible
            resp_ov = (
                p.responsive.model_dump(mode="json", exclude_none=True)
                if (p and p.responsive is not None)
                else ((w.display_options or {}).get("responsive") or {})
            )
            if resp_ov:
                overrides[str(w.id)] = resp_ov
            boxes.append(
                LayoutBox(
                    key=str(w.id),
                    widget_type=w.widget_type,
                    chart_type=w.chart_type,
                    position_x=px,
                    position_y=py,
                    width=pw,
                    height=ph,
                    display_order=order,
                    is_visible=vis,
                )
            )

        res = validate_responsive_layout(
            boxes,
            grid_cfg,
            per_widget_overrides=overrides,
            normalize_missing=request.normalize_responsive,
        )
        return {
            "valid": True,
            "layout_config": grid_cfg.model_dump(mode="json"),
            "layout_validation": res,
            "normalized_placements": res["normalized_placements"],
        }

    @staticmethod
    def update_layout(
        db: Session,
        actor: ActorIdentity,
        dashboard_id: uuid.UUID,
        request: DashboardLayoutUpdateRequest,
    ) -> dict[str, Any]:
        """Atomically validate and apply responsive grid layout settings to dashboard draft."""
        dashboard, _ctx = _resolve_dashboard_access(
            db,
            actor,
            dashboard_id,
            ProjectPermission.CREATE_CUSTOMIZE_DASHBOARD,
            for_update=True,
            include_widgets=True,
        )
        _ensure_not_archived(dashboard)
        _check_expected_version(dashboard, request.expected_version)

        widgets_by_id = {w.id: w for w in dashboard.widgets}
        seen_ids: set[uuid.UUID] = set()
        for p in request.placements:
            if p.widget_id in seen_ids:
                raise ValidationError(
                    f"Duplicate widget_id '{p.widget_id}' in layout placements.",
                    details={"code": "INVALID_RESPONSIVE_LAYOUT"},
                )
            seen_ids.add(p.widget_id)
            if p.widget_id not in widgets_by_id:
                raise NotFoundError(
                    f"Widget '{p.widget_id}' does not belong to dashboard '{dashboard_id}'."
                )

        grid_cfg = LayoutGridConfig.model_validate(request.layout_config or {})
        placement_by_id = {p.widget_id: p for p in request.placements}

        boxes: list[LayoutBox] = []
        overrides: dict[str, dict[str, Any]] = {}
        for w in dashboard.widgets:
            p = placement_by_id.get(w.id)
            px = p.position_x if (p and p.position_x is not None) else w.position_x
            py = p.position_y if (p and p.position_y is not None) else w.position_y
            pw = p.width if (p and p.width is not None) else w.width
            ph = p.height if (p and p.height is not None) else w.height
            order = p.display_order if p is not None else w.display_order
            vis = p.is_visible if (p and p.is_visible is not None) else w.is_visible
            resp_ov = (
                p.responsive.model_dump(mode="json", exclude_none=True)
                if (p and p.responsive is not None)
                else ((w.display_options or {}).get("responsive") or {})
            )
            if resp_ov:
                overrides[str(w.id)] = resp_ov
            boxes.append(
                LayoutBox(
                    key=str(w.id),
                    widget_type=w.widget_type,
                    chart_type=w.chart_type,
                    position_x=px,
                    position_y=py,
                    width=pw,
                    height=ph,
                    display_order=order,
                    is_visible=vis,
                )
            )

        res = validate_responsive_layout(
            boxes,
            grid_cfg,
            per_widget_overrides=overrides,
            normalize_missing=request.normalize_responsive,
        )

        # Commit atomic placement changes to widgets & dashboard
        normalized = res["normalized_placements"]
        for w in dashboard.widgets:
            w_norm = normalized[str(w.id)]
            lg = w_norm["lg"]
            p = placement_by_id.get(w.id)
            w.position_x = int(lg["x"])
            w.position_y = int(lg["y"])
            w.width = int(lg["w"])
            w.height = int(lg["h"])
            if p is not None:
                w.display_order = p.display_order
                if p.is_visible is not None:
                    w.is_visible = p.is_visible
            disp = dict(w.display_options or {})
            disp["schema_version"] = max(2, int(disp.get("schema_version", 2)))
            disp["responsive"] = {
                "lg": {k: lg[k] for k in ("x", "y", "w", "h", "hidden")},
                "md": {k: w_norm["md"][k] for k in ("x", "y", "w", "h", "hidden")},
                "sm": {k: w_norm["sm"][k] for k in ("x", "y", "w", "h", "hidden")},
            }
            w.display_options = disp

        dashboard.layout_config = grid_cfg.model_dump(mode="json")
        _bump_dashboard_version_atomic(db, dashboard, updated_by=actor.user_id)
        _create_revision_record(
            db,
            dashboard,
            list(dashboard.widgets),
            actor_id=actor.user_id,
            change_summary="Updated responsive dashboard layout",
        )
        _commit_dashboard_transaction(db)
        db.refresh(dashboard)
        return DashboardService._format_dashboard_detail(
            dashboard, list(dashboard.widgets), serving_snapshot="draft"
        )

    @staticmethod
    def apply_theme_preset(
        db: Session,
        actor: ActorIdentity,
        dashboard_id: uuid.UUID,
        request: ThemePresetApplyRequest,
    ) -> dict[str, Any]:
        """Preview or apply a built-in deterministic presentation preset to a draft."""
        dashboard, _ctx = _resolve_dashboard_access(
            db,
            actor,
            dashboard_id,
            ProjectPermission.CREATE_CUSTOMIZE_DASHBOARD,
            for_update=not request.preview_only,
            include_widgets=True,
        )
        new_theme = build_theme_from_preset(request.preset, mode=request.mode)
        if request.preview_only:
            return {
                "preview_only": True,
                "dashboard_id": dashboard.id,
                "theme_config": new_theme,
                "version_number": dashboard.version_number,
            }

        _ensure_not_archived(dashboard)
        _check_expected_version(dashboard, request.expected_version)
        dashboard.theme_config = new_theme
        _bump_dashboard_version_atomic(db, dashboard, updated_by=actor.user_id)
        _create_revision_record(
            db,
            dashboard,
            list(dashboard.widgets),
            actor_id=actor.user_id,
            change_summary=f"Applied theme preset '{request.preset}' ({request.mode})",
        )
        _commit_dashboard_transaction(db)
        db.refresh(dashboard)
        return {
            "preview_only": False,
            "dashboard_id": dashboard.id,
            "theme_config": dashboard.theme_config,
            "version_number": dashboard.version_number,
        }

    @staticmethod
    def validate_filters(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dashboard_id: uuid.UUID,
        filters: list[Any],
    ) -> dict[str, Any]:
        """Validate multi-dataset filter mappings and widget compatibility without persisting."""
        dashboard, _ctx = _resolve_dashboard_access(
            db,
            actor,
            dashboard_id,
            ProjectPermission.CREATE_CUSTOMIZE_DASHBOARD,
            include_widgets=True,
        )
        from app.schemas.dashboard import DashboardFilterSpec

        errors: list[dict[str, Any]] = []
        warnings: list[dict[str, Any]] = []
        compat: list[dict[str, Any]] = []
        try:
            specs = [DashboardFilterSpec.model_validate(item) for item in filters]
            _norm, compat, f_warns = validate_dashboard_filters(
                db,
                actor,
                storage,
                workspace_id=dashboard.workspace_id,
                project_id=dashboard.project_id,
                filters=specs,
                settings=settings,
                widgets=list(dashboard.widgets),
            )
            for fw in f_warns:
                warnings.append(
                    {
                        "error_code": "FILTER_COMPATIBILITY_WARNING",
                        "path": "filters",
                        "message": fw,
                        "severity": "WARNING",
                    }
                )
        except Exception as exc:
            from app.core.exceptions import AppError

            code = "INVALID_FILTER_MAPPING"
            if isinstance(exc, AppError) and isinstance(exc.details, dict):
                code = str(exc.details.get("code") or code)
            errors.append(
                {
                    "error_code": code,
                    "path": "filters",
                    "message": getattr(exc, "message", str(exc)),
                    "severity": "ERROR",
                    "suggested_correction": (
                        "Verify mapped datasets, column names, types & operators."
                    ),
                }
            )
        return {
            "valid": len(errors) == 0,
            "errors": errors,
            "warnings": warnings,
            "filters": compat,
        }

    @staticmethod
    def update_interactions(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dashboard_id: uuid.UUID,
        request: DashboardInteractionsUpdateRequest,
    ) -> dict[str, Any]:
        """Atomically validate and save declarative widget interactions on a dashboard draft."""
        dashboard, _ctx = _resolve_dashboard_access(
            db,
            actor,
            dashboard_id,
            ProjectPermission.CREATE_CUSTOMIZE_DASHBOARD,
            for_update=True,
            include_widgets=True,
        )
        _ensure_not_archived(dashboard)
        _check_expected_version(dashboard, request.expected_version)

        widgets = list(dashboard.widgets)
        validate_dashboard_interactions(
            db,
            actor,
            storage,
            settings,
            widgets=widgets,
            interactions=request.interactions,
            default_filters=list(dashboard.default_filters or []),
        )
        apply_interactions_to_widgets(widgets, request.interactions)
        _bump_dashboard_version_atomic(db, dashboard, updated_by=actor.user_id)
        _create_revision_record(
            db,
            dashboard,
            widgets,
            actor_id=actor.user_id,
            change_summary="Updated widget interaction graph",
        )
        _commit_dashboard_transaction(db)
        db.refresh(dashboard)
        return DashboardService._format_dashboard_detail(
            dashboard, widgets, serving_snapshot="draft"
        )

    @staticmethod
    def validate_configuration(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dashboard_id: uuid.UUID,
        request: DashboardConfigurationPatchRequest,
    ) -> dict[str, Any]:
        """Run full centralized validation without modifying stored configuration."""
        dashboard, _ctx = _resolve_dashboard_access(
            db,
            actor,
            dashboard_id,
            ProjectPermission.CREATE_CUSTOMIZE_DASHBOARD,
            include_widgets=True,
        )
        sim = validate_proposed_dashboard_configuration(
            db,
            actor,
            settings,
            storage,
            dashboard=dashboard,
            widgets=list(dashboard.widgets),
            patch=request,
            strict_raise=False,
        )
        return {
            "valid": len(sim.errors) == 0,
            "dashboard_id": dashboard.id,
            "config_schema_version": settings.DASHBOARD_CONFIG_SCHEMA_VERSION,
            "errors": sim.errors,
            "warnings": sim.warnings,
            "layout_validation": sim.layout_validation,
            "filter_compatibility": sim.filter_compatibility,
            "interaction_validation": sim.interaction_validation,
        }

    @staticmethod
    def preview_configuration(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dashboard_id: uuid.UUID,
        request: DashboardConfigurationPatchRequest,
    ) -> dict[str, Any]:
        """Validate and preview bounded widget data for proposed draft customizations."""
        dashboard, _ctx = _resolve_dashboard_access(
            db,
            actor,
            dashboard_id,
            ProjectPermission.CREATE_CUSTOMIZE_DASHBOARD,
            include_widgets=True,
        )
        sim = validate_proposed_dashboard_configuration(
            db,
            actor,
            settings,
            storage,
            dashboard=dashboard,
            widgets=list(dashboard.widgets),
            patch=request,
            strict_raise=False,
        )
        if sim.errors:
            return {
                "validated_config": {
                    "name": sim.name,
                    "description": sim.description,
                    "layout_config": sim.layout_config,
                    "theme_config": sim.theme_config,
                    "default_filters": sim.default_filters,
                    "interactions": sim.interactions,
                    "widget_count": len(sim.widgets),
                },
                "layout_validation": sim.layout_validation or {"valid": False},
                "widget_validations": [],
                "filter_compatibility": sim.filter_compatibility,
                "interaction_validation": sim.interaction_validation,
                "issues": [*sim.errors, *sim.warnings],
                "widget_previews": [],
                "warnings": [w["message"] for w in sim.warnings],
                "safe_to_save": False,
            }

        previews: list[dict[str, Any]] = []
        warn_msgs = [w["message"] for w in sim.warnings]
        widget_vals: list[dict[str, Any]] = []
        from app.models.enums import ChartType, WidgetType

        for idx, sw in enumerate(sim.widgets):
            w_type = (
                sw["widget_type"]
                if isinstance(sw["widget_type"], WidgetType)
                else WidgetType(sw["widget_type"])
            )
            c_type = (
                sw["chart_type"]
                if (sw["chart_type"] is None or isinstance(sw["chart_type"], ChartType))
                else ChartType(sw["chart_type"])
            )
            widget_vals.append(
                {
                    "index": idx,
                    "widget_id": str(sw["id"]),
                    "title": sw["title"],
                    "valid": True,
                    "is_visible": bool(sw["is_visible"]),
                }
            )
            if not sw["is_visible"]:
                warn_msgs.append(f"Skipped preview execution for hidden widget '{sw['title']}'.")
                continue
            previews.append(
                execute_widget_data(
                    db,
                    actor,
                    settings,
                    storage,
                    dashboard_id=dashboard.id,
                    widget_id=sw["id"],
                    project_id=dashboard.project_id,
                    workspace_id=dashboard.workspace_id,
                    title=str(sw["title"]),
                    widget_type=w_type,
                    chart_type=c_type,
                    dataset_id=sw["dataset_id"],
                    dataset_version_id=sw["dataset_version_id"],
                    cleaning_run_id=sw["cleaning_run_id"],
                    expected_source_checksum=sw["expected_source_checksum"],
                    configuration=sw["configuration"],
                    data_source_config=sw["data_source_config"],
                    dashboard_default_filters=sim.default_filters,
                    use_cache=False,
                )
            )

        return {
            "validated_config": {
                "name": sim.name,
                "description": sim.description,
                "layout_config": sim.layout_config,
                "theme_config": sim.theme_config,
                "default_filters": sim.default_filters,
                "interactions": sim.interactions,
                "widget_count": len(sim.widgets),
            },
            "layout_validation": sim.layout_validation or {"valid": True},
            "widget_validations": widget_vals,
            "filter_compatibility": sim.filter_compatibility,
            "interaction_validation": sim.interaction_validation,
            "issues": sim.warnings,
            "widget_previews": previews,
            "warnings": warn_msgs,
            "safe_to_save": True,
        }

    @staticmethod
    def customize_configuration(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dashboard_id: uuid.UUID,
        request: DashboardConfigurationPatchRequest,
    ) -> dict[str, Any]:
        """Atomically validate and apply multi-part dashboard customizations to draft."""
        dashboard, _ctx = _resolve_dashboard_access(
            db,
            actor,
            dashboard_id,
            ProjectPermission.CREATE_CUSTOMIZE_DASHBOARD,
            for_update=True,
            include_widgets=True,
        )
        _ensure_not_archived(dashboard)
        _check_expected_version(dashboard, request.expected_version)

        sim = validate_proposed_dashboard_configuration(
            db,
            actor,
            settings,
            storage,
            dashboard=dashboard,
            widgets=list(dashboard.widgets),
            patch=request,
            strict_raise=True,
        )

        if request.name is not None:
            clean_name, name_norm = _normalize_dashboard_name(sim.name)
            dup = DashboardRepository.get_active_by_normalized_name(
                db,
                project_id=dashboard.project_id,
                name_normalized=name_norm,
                exclude_dashboard_id=dashboard.id,
            )
            if dup is not None:
                raise ConflictError(
                    f"An active dashboard named '{clean_name}' already exists in this project.",
                    details={"code": "DUPLICATE_DASHBOARD_NAME"},
                )
            dashboard.name = clean_name

        dashboard.description = sim.description
        dashboard.layout_config = sim.layout_config
        dashboard.theme_config = sim.theme_config
        dashboard.default_filters = sim.default_filters
        dashboard.metadata_json = sim.metadata

        sim_by_id = {sw["id"]: sw for sw in sim.widgets}
        for w in dashboard.widgets:
            sw = sim_by_id[w.id]
            w.title = sw["title"]
            w.description = sw["description"]
            w.widget_type = sw["widget_type"]
            w.chart_type = sw["chart_type"]
            w.dataset_id = sw["dataset_id"]
            w.dataset_version_id = sw["dataset_version_id"]
            w.cleaning_run_id = sw["cleaning_run_id"]
            w.expected_source_checksum = sw["expected_source_checksum"]
            w.position_x = int(sw["position_x"])
            w.position_y = int(sw["position_y"])
            w.width = int(sw["width"])
            w.height = int(sw["height"])
            w.display_order = int(sw["display_order"])
            w.is_visible = bool(sw["is_visible"])
            w.configuration = sw["configuration"]
            w.data_source_config = sw["data_source_config"]
            w.display_options = sw["display_options"]

        if request.interactions is not None:
            apply_interactions_to_widgets(
                list(dashboard.widgets),
                [WidgetInteractionSpec.model_validate(i) for i in sim.interactions],
            )

        _bump_dashboard_version_atomic(db, dashboard, updated_by=actor.user_id)
        _create_revision_record(
            db,
            dashboard,
            list(dashboard.widgets),
            actor_id=actor.user_id,
            change_summary=request.change_summary,
        )
        _commit_dashboard_transaction(db)
        db.refresh(dashboard)
        return DashboardService._format_dashboard_detail(
            dashboard, list(dashboard.widgets), serving_snapshot="draft"
        )

    @staticmethod
    def execute_interaction(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dashboard_id: uuid.UUID,
        request: WidgetInteractionExecuteRequest,
    ) -> dict[str, Any]:
        """Execute a registered interaction rule against published (or draft for editors/admins)."""
        dashboard, ctx = _resolve_dashboard_access(
            db,
            actor,
            dashboard_id,
            ProjectPermission.VIEW_PUBLISHED_DASHBOARD,
            include_widgets=True,
        )
        is_viewer = ctx.effective_project_role == ProjectRole.VIEWER
        if is_viewer and (
            request.snapshot == "draft" or dashboard.status != DashboardStatus.PUBLISHED
        ):
            raise ForbiddenError("Viewers may only trigger interactions on published dashboards.")

        use_published = is_viewer or request.snapshot == "published"
        if use_published:
            if dashboard.published_revision_id is None:
                raise NotFoundError("Dashboard has no published snapshot.")
            rev = DashboardRepository.get_revision_by_id(
                db,
                workspace_id=dashboard.workspace_id,
                project_id=dashboard.project_id,
                dashboard_id=dashboard.id,
                revision_id=dashboard.published_revision_id,
            )
            if rev is None:
                raise NotFoundError("Published snapshot not found.")
            widgets_snaps = list(rev.widgets_snapshot or [])
            default_filters = list(rev.default_filters or [])
        else:
            widgets_snaps = [_snapshot_widget_dict(w) for w in dashboard.widgets]
            default_filters = list(dashboard.default_filters or [])

        return execute_widget_interaction(
            db,
            actor,
            settings,
            storage,
            dashboard_id=dashboard.id,
            project_id=dashboard.project_id,
            workspace_id=dashboard.workspace_id,
            widgets_snapshot=widgets_snaps,
            default_filters=default_filters,
            request=request,
        )

    @staticmethod
    def _format_dashboard_detail(
        dashboard: Dashboard,
        widgets: list[DashboardWidget],
        *,
        serving_snapshot: Literal["draft", "published"],
        generation_summary: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        grid_cols = int((dashboard.layout_config or {}).get("columns", 12))
        ordered = sorted(widgets, key=lambda w: w.display_order)
        widget_dicts = [
            _enrich_widget_dict(
                _snapshot_widget_dict(w),
                desktop_columns=grid_cols,
                layout_config=dashboard.layout_config,
            )
            for w in ordered
        ]
        normalized_theme = DashboardThemeConfig.model_validate(
            dashboard.theme_config or {}
        ).model_dump(mode="json")
        return {
            "id": dashboard.id,
            "workspace_id": dashboard.workspace_id,
            "project_id": dashboard.project_id,
            "name": dashboard.name,
            "description": dashboard.description,
            "status": dashboard.status,
            "visibility": dashboard.visibility,
            "version_number": dashboard.version_number,
            "published_revision_id": dashboard.published_revision_id,
            "published_revision_number": dashboard.published_revision_number,
            "created_by": dashboard.created_by,
            "updated_by": dashboard.updated_by,
            "created_at": dashboard.created_at,
            "updated_at": dashboard.updated_at,
            "published_at": dashboard.published_at,
            "archived_at": dashboard.archived_at,
            "config_schema_version": 2,
            "layout_config": LayoutGridConfig.model_validate(
                dashboard.layout_config or {}
            ).model_dump(mode="json"),
            "theme_config": normalized_theme,
            "default_filters": dashboard.default_filters,
            "interactions": extract_interactions_from_widgets(widget_dicts),
            "metadata": dashboard.metadata_json,
            "widgets": widget_dicts,
            "serving_snapshot": serving_snapshot,
            "generation_summary": generation_summary,
        }

    @staticmethod
    def _format_published_detail(
        dashboard: Dashboard,
        rev: DashboardRevision,
    ) -> dict[str, Any]:
        grid_cols = int((rev.layout_config or {}).get("columns", 12))
        ordered_snaps = sorted(
            rev.widgets_snapshot or [],
            key=lambda w: int(w.get("display_order", 0)),
        )
        widget_dicts = [
            _enrich_widget_dict(
                w,
                desktop_columns=grid_cols,
                layout_config=rev.layout_config,
            )
            for w in ordered_snaps
        ]
        normalized_theme = DashboardThemeConfig.model_validate(rev.theme_config or {}).model_dump(
            mode="json"
        )
        return {
            "id": dashboard.id,
            "workspace_id": dashboard.workspace_id,
            "project_id": dashboard.project_id,
            "name": rev.dashboard_name or dashboard.name,
            "description": (
                rev.dashboard_description
                if rev.dashboard_name is not None
                else dashboard.description
            ),
            "status": dashboard.status,
            "visibility": dashboard.visibility,
            "version_number": dashboard.version_number,
            "published_revision_id": dashboard.published_revision_id,
            "published_revision_number": dashboard.published_revision_number,
            "created_by": dashboard.created_by,
            "updated_by": rev.created_by,
            "created_at": dashboard.created_at,
            "updated_at": rev.created_at,
            "published_at": rev.published_at or dashboard.published_at,
            "archived_at": dashboard.archived_at,
            "config_schema_version": 2,
            "layout_config": LayoutGridConfig.model_validate(rev.layout_config or {}).model_dump(
                mode="json"
            ),
            "theme_config": normalized_theme,
            "default_filters": rev.default_filters,
            "interactions": extract_interactions_from_widgets(widget_dicts),
            "metadata": dashboard.metadata_json,
            "widgets": widget_dicts,
            "serving_snapshot": "published",
            "generation_summary": None,
        }
