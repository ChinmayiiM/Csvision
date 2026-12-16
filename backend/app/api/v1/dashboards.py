"""Phase 6 Automatic Dashboard Generation & Dashboard Management REST APIs."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_app_settings, get_current_actor, get_db, get_storage
from app.core.config import Settings
from app.models.enums import DashboardStatus
from app.schemas.common import PaginatedResponse, PaginationMeta
from app.schemas.dashboard import (
    DashboardCreateRequest,
    DashboardDetailResponse,
    DashboardDuplicateRequest,
    DashboardFilterSpec,
    DashboardGenerateRequest,
    DashboardPreviewRequest,
    DashboardPreviewResponse,
    DashboardPublishRequest,
    DashboardRecommendRequest,
    DashboardRecommendResponse,
    DashboardReorderRequest,
    DashboardRevisionResponse,
    DashboardSummaryResponse,
    DashboardUpdateRequest,
    DashboardWidgetCreateRequest,
    DashboardWidgetResponse,
    DashboardWidgetUpdateRequest,
    WidgetDataResponse,
)
from app.schemas.dashboard_customization import (
    DashboardConfigurationPatchRequest,
    DashboardConfigurationValidationResponse,
    DashboardFilterValidationResponse,
    DashboardInteractionsUpdateRequest,
    DashboardLayoutUpdateRequest,
    ThemePresetApplyRequest,
    WidgetInteractionExecuteRequest,
    WidgetInteractionExecuteResponse,
)
from app.services.dashboard_service import DashboardService
from app.services.permission_service import ActorIdentity
from app.storage.base import StorageBackend

project_dashboards_router = APIRouter(
    prefix="/projects/{project_id}/dashboards",
    tags=["Dashboards"],
)
dashboards_router = APIRouter(
    prefix="/dashboards/{dashboard_id}",
    tags=["Dashboards"],
)


@project_dashboards_router.post(
    "/recommend",
    response_model=DashboardRecommendResponse,
    summary="Recommend non-redundant analytical widgets without persisting a dashboard",
)
def recommend_dashboard(
    project_id: uuid.UUID,
    payload: DashboardRecommendRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DashboardRecommendResponse:
    res = DashboardService.recommend(db, actor, settings, storage, project_id, payload)
    return DashboardRecommendResponse.model_validate(res)


@project_dashboards_router.post(
    "/preview",
    response_model=DashboardPreviewResponse,
    summary="Validate layout, widgets, and compute sample widget data without persisting",
)
def preview_dashboard(
    project_id: uuid.UUID,
    payload: DashboardPreviewRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DashboardPreviewResponse:
    res = DashboardService.preview_dashboard(db, actor, settings, storage, project_id, payload)
    return DashboardPreviewResponse.model_validate(res)


@project_dashboards_router.post(
    "/generate",
    response_model=DashboardDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Automatically generate and save a DRAFT dashboard from a dataset source",
)
def generate_dashboard(
    project_id: uuid.UUID,
    payload: DashboardGenerateRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DashboardDetailResponse:
    res = DashboardService.generate_dashboard(db, actor, settings, storage, project_id, payload)
    return DashboardDetailResponse.model_validate(res)


@project_dashboards_router.post(
    "",
    response_model=DashboardDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new DRAFT dashboard with optional validated widgets",
)
def create_dashboard(
    project_id: uuid.UUID,
    payload: DashboardCreateRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DashboardDetailResponse:
    res = DashboardService.create_dashboard(db, actor, settings, storage, project_id, payload)
    return DashboardDetailResponse.model_validate(res)


@project_dashboards_router.get(
    "",
    response_model=PaginatedResponse[DashboardSummaryResponse],
    summary="List dashboards inside a project (viewers see published dashboards only)",
)
def list_project_dashboards(
    project_id: uuid.UUID,
    status_filter: DashboardStatus | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None, max_length=120),
    sort_by: Literal["name", "created_at", "updated_at", "published_at"] = Query(
        default="updated_at"
    ),
    sort_order: Literal["asc", "desc"] = Query(default="desc"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> PaginatedResponse[DashboardSummaryResponse]:
    items, total = DashboardService.list_dashboards(
        db,
        actor,
        project_id,
        status=status_filter,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse(
        items=[DashboardSummaryResponse.model_validate(item) for item in items],
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@dashboards_router.get(
    "",
    response_model=DashboardDetailResponse,
    summary="Retrieve full dashboard configuration, layout, filters, and widgets",
)
def get_dashboard(
    dashboard_id: uuid.UUID,
    snapshot: Literal["auto", "draft", "published"] = Query(default="auto"),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> DashboardDetailResponse:
    res = DashboardService.get_dashboard_detail(db, actor, dashboard_id, snapshot=snapshot)
    return DashboardDetailResponse.model_validate(res)


@dashboards_router.patch(
    "",
    response_model=DashboardDetailResponse,
    summary="Update draft dashboard metadata, layout, theme, or shared filters",
)
def update_dashboard(
    dashboard_id: uuid.UUID,
    payload: DashboardUpdateRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DashboardDetailResponse:
    res = DashboardService.update_dashboard(
        db, actor, settings, dashboard_id, payload, storage=storage
    )
    return DashboardDetailResponse.model_validate(res)


@dashboards_router.post(
    "/archive",
    response_model=DashboardSummaryResponse,
    summary="Archive a dashboard cleanly while releasing its project-scoped name",
)
def archive_dashboard(
    dashboard_id: uuid.UUID,
    expected_version: int | None = Query(default=None, ge=1),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> DashboardSummaryResponse:
    dash = DashboardService.archive_dashboard(
        db, actor, dashboard_id, expected_version=expected_version
    )
    return DashboardSummaryResponse.model_validate(dash)


@dashboards_router.post(
    "/duplicate",
    response_model=DashboardDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Duplicate an accessible dashboard into a new DRAFT copy",
)
def duplicate_dashboard(
    dashboard_id: uuid.UUID,
    payload: DashboardDuplicateRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> DashboardDetailResponse:
    res = DashboardService.duplicate_dashboard(db, actor, dashboard_id, payload)
    return DashboardDetailResponse.model_validate(res)


@dashboards_router.post(
    "/publish",
    response_model=DashboardDetailResponse,
    summary="Publish validated dashboard draft into an immutable published revision snapshot",
)
def publish_dashboard(
    dashboard_id: uuid.UUID,
    payload: DashboardPublishRequest = Body(default_factory=DashboardPublishRequest),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> DashboardDetailResponse:
    res = DashboardService.publish_dashboard(db, actor, dashboard_id, payload)
    return DashboardDetailResponse.model_validate(res)


@dashboards_router.post(
    "/unpublish",
    response_model=DashboardDetailResponse,
    summary="Unpublish a dashboard cleanly back to DRAFT while preserving revision snapshots",
)
def unpublish_dashboard(
    dashboard_id: uuid.UUID,
    expected_version: int | None = Query(default=None, ge=1),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> DashboardDetailResponse:
    res = DashboardService.unpublish_dashboard(
        db, actor, dashboard_id, expected_version=expected_version
    )
    return DashboardDetailResponse.model_validate(res)


@dashboards_router.post(
    "/widgets",
    response_model=DashboardWidgetResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a validated widget to a draft dashboard",
)
def add_dashboard_widget(
    dashboard_id: uuid.UUID,
    payload: DashboardWidgetCreateRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DashboardWidgetResponse:
    w = DashboardService.add_widget(db, actor, settings, storage, dashboard_id, payload)
    return DashboardWidgetResponse.model_validate(w)


@dashboards_router.get(
    "/widgets",
    response_model=list[DashboardWidgetResponse],
    summary="List ordered widgets for the draft or published dashboard snapshot",
)
def list_dashboard_widgets(
    dashboard_id: uuid.UUID,
    snapshot: Literal["auto", "draft", "published"] = Query(default="auto"),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> list[DashboardWidgetResponse]:
    items = DashboardService.list_widgets(db, actor, dashboard_id, snapshot=snapshot)
    return [DashboardWidgetResponse.model_validate(item) for item in items]


@dashboards_router.post(
    "/widgets/reorder",
    response_model=list[DashboardWidgetResponse],
    summary="Reorder or reposition dashboard widgets cleanly with overlap validation",
)
def reorder_dashboard_widgets(
    dashboard_id: uuid.UUID,
    payload: DashboardReorderRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> list[DashboardWidgetResponse]:
    items = DashboardService.reorder_widgets(db, actor, dashboard_id, payload)
    return [DashboardWidgetResponse.model_validate(item) for item in items]


@dashboards_router.patch(
    "/widgets/{widget_id}",
    response_model=DashboardWidgetResponse,
    summary="Update a widget configuration, position, or visibility in the dashboard draft",
)
def update_dashboard_widget(
    dashboard_id: uuid.UUID,
    widget_id: uuid.UUID,
    payload: DashboardWidgetUpdateRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DashboardWidgetResponse:
    w = DashboardService.update_widget(
        db, actor, settings, storage, dashboard_id, widget_id, payload
    )
    return DashboardWidgetResponse.model_validate(w)


@dashboards_router.delete(
    "/widgets/{widget_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a widget from a draft dashboard",
)
def delete_dashboard_widget(
    dashboard_id: uuid.UUID,
    widget_id: uuid.UUID,
    expected_version: int | None = Query(default=None, ge=1),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> None:
    DashboardService.delete_widget(
        db, actor, dashboard_id, widget_id, expected_version=expected_version
    )


@dashboards_router.get(
    "/widgets/{widget_id}/data",
    response_model=WidgetDataResponse,
    summary=(
        "Execute Phase 5 analytics for a specific dashboard widget with validated runtime filters"
    ),
)
def get_dashboard_widget_data(
    dashboard_id: uuid.UUID,
    widget_id: uuid.UUID,
    snapshot: Literal["auto", "draft", "published"] = Query(default="auto"),
    filters: str | None = Query(default=None, max_length=4000),
    dashboard_filters: str | None = Query(default=None, max_length=2000),
    page: int = Query(default=1, ge=1, le=500),
    page_size: int | None = Query(default=None, ge=1, le=100),
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> WidgetDataResponse:
    res = DashboardService.get_widget_data(
        db,
        actor,
        settings,
        storage,
        dashboard_id,
        widget_id,
        snapshot=snapshot,
        filters_json=filters,
        dashboard_filters_json=dashboard_filters,
        page=page,
        page_size=page_size,
    )
    return WidgetDataResponse.model_validate(res)


@dashboards_router.get(
    "/revisions",
    response_model=PaginatedResponse[DashboardRevisionResponse],
    summary="List dashboard revision snapshots",
)
def list_dashboard_revisions(
    dashboard_id: uuid.UUID,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> PaginatedResponse[DashboardRevisionResponse]:
    items, total = DashboardService.list_revisions(
        db, actor, dashboard_id, limit=limit, offset=offset
    )
    return PaginatedResponse(
        items=[DashboardRevisionResponse.model_validate(item) for item in items],
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@dashboards_router.get(
    "/revisions/{revision_id}",
    response_model=DashboardRevisionResponse,
    summary="Retrieve a specific immutable dashboard revision snapshot",
)
def get_dashboard_revision(
    dashboard_id: uuid.UUID,
    revision_id: uuid.UUID,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> DashboardRevisionResponse:
    rev = DashboardService.get_revision(db, actor, dashboard_id, revision_id)
    return DashboardRevisionResponse.model_validate(rev)


@dashboards_router.post(
    "/configuration/validate",
    response_model=DashboardConfigurationValidationResponse,
    summary="Validate proposed customization, widgets, layouts, theme, filters & interactions",
)
def validate_dashboard_configuration(
    dashboard_id: uuid.UUID,
    payload: DashboardConfigurationPatchRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DashboardConfigurationValidationResponse:
    res = DashboardService.validate_configuration(
        db, actor, settings, storage, dashboard_id, payload
    )
    return DashboardConfigurationValidationResponse.model_validate(res)


@dashboards_router.post(
    "/configuration/preview",
    response_model=DashboardPreviewResponse,
    summary="Validate and compute bounded widget previews for draft customization without saving",
)
def preview_dashboard_configuration(
    dashboard_id: uuid.UUID,
    payload: DashboardConfigurationPatchRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DashboardPreviewResponse:
    res = DashboardService.preview_configuration(
        db, actor, settings, storage, dashboard_id, payload
    )
    return DashboardPreviewResponse.model_validate(res)


@dashboards_router.patch(
    "/configuration",
    response_model=DashboardDetailResponse,
    summary="Atomically validate and apply multi-part customizations to a dashboard draft",
)
def customize_dashboard_configuration(
    dashboard_id: uuid.UUID,
    payload: DashboardConfigurationPatchRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DashboardDetailResponse:
    res = DashboardService.customize_configuration(
        db, actor, settings, storage, dashboard_id, payload
    )
    return DashboardDetailResponse.model_validate(res)


@dashboards_router.post(
    "/layout/validate",
    summary="Validate proposed responsive lg/md/sm layout configuration without persisting",
)
def validate_dashboard_layout(
    dashboard_id: uuid.UUID,
    payload: DashboardLayoutUpdateRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return DashboardService.validate_layout(db, actor, dashboard_id, payload)


@dashboards_router.put(
    "/layout",
    response_model=DashboardDetailResponse,
    summary="Atomically validate and save responsive lg/md/sm layout configuration to draft",
)
def update_dashboard_layout(
    dashboard_id: uuid.UUID,
    payload: DashboardLayoutUpdateRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> DashboardDetailResponse:
    res = DashboardService.update_layout(db, actor, dashboard_id, payload)
    return DashboardDetailResponse.model_validate(res)


@dashboards_router.post(
    "/theme/apply-preset",
    summary="Preview or apply a built-in presentation preset to a dashboard draft",
)
def apply_dashboard_theme_preset(
    dashboard_id: uuid.UUID,
    payload: ThemePresetApplyRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return DashboardService.apply_theme_preset(db, actor, dashboard_id, payload)


@dashboards_router.post(
    "/filters/validate",
    response_model=DashboardFilterValidationResponse,
    summary="Validate dashboard filters and widget compatibility without persisting",
)
def validate_dashboard_filters_endpoint(
    dashboard_id: uuid.UUID,
    filters: list[DashboardFilterSpec],
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DashboardFilterValidationResponse:
    res = DashboardService.validate_filters(db, actor, settings, storage, dashboard_id, filters)
    return DashboardFilterValidationResponse.model_validate(res)


@dashboards_router.put(
    "/interactions",
    response_model=DashboardDetailResponse,
    summary="Atomically validate and replace declarative widget interactions on a dashboard draft",
)
def update_dashboard_interactions(
    dashboard_id: uuid.UUID,
    payload: DashboardInteractionsUpdateRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DashboardDetailResponse:
    res = DashboardService.update_interactions(db, actor, settings, storage, dashboard_id, payload)
    return DashboardDetailResponse.model_validate(res)


@dashboards_router.post(
    "/interactions/execute",
    response_model=WidgetInteractionExecuteResponse,
    summary="Execute a configured widget interaction against compatible target widgets",
)
def execute_dashboard_interaction(
    dashboard_id: uuid.UUID,
    payload: WidgetInteractionExecuteRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> WidgetInteractionExecuteResponse:
    res = DashboardService.execute_interaction(db, actor, settings, storage, dashboard_id, payload)
    return WidgetInteractionExecuteResponse.model_validate(res)
