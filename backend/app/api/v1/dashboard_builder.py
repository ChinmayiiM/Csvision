"""Schema-aware Phase 7 dashboard builder metadata & discovery REST APIs."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_app_settings, get_current_actor, get_db, get_storage
from app.core.config import Settings
from app.core.exceptions import ForbiddenError
from app.models.enums import UserStatus
from app.schemas.common import PaginatedResponse, PaginationMeta
from app.schemas.dashboard_customization import DashboardFieldsResponse, WidgetTypeMetadataItem
from app.services.dashboard_builder_service import DashboardBuilderService
from app.services.dashboard_theme_service import list_theme_presets
from app.services.permission_service import ActorIdentity
from app.storage.base import StorageBackend

project_builder_router = APIRouter(
    prefix="/projects/{project_id}/dashboard-builder",
    tags=["Dashboard Builder Metadata"],
)
dataset_builder_router = APIRouter(
    prefix="/datasets/{dataset_id}/versions/{version_id}",
    tags=["Dashboard Builder Metadata"],
)
builder_catalog_router = APIRouter(
    prefix="/dashboard-builder",
    tags=["Dashboard Builder Metadata"],
)


def _require_active_actor(actor: ActorIdentity) -> ActorIdentity:
    if actor.status != UserStatus.ACTIVE:
        raise ForbiddenError("User identity is not active.")
    return actor


@project_builder_router.get(
    "/metadata",
    summary=(
        "Retrieve project builder capabilities, limits, breakpoints, presets, widgets & datasets"
    ),
)
def get_project_builder_metadata(
    project_id: uuid.UUID,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return DashboardBuilderService.get_project_builder_metadata(
        db, actor, settings, project_id=project_id
    )


@project_builder_router.get(
    "/datasets",
    response_model=PaginatedResponse[dict[str, Any]],
    summary="List project datasets with completed versions & cleaning runs for widget binding",
)
def list_project_builder_datasets(
    project_id: uuid.UUID,
    search: str | None = Query(default=None, max_length=120),
    include_archived: bool = Query(default=False),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> PaginatedResponse[dict[str, Any]]:
    items, total = DashboardBuilderService.list_builder_datasets(
        db,
        actor,
        project_id=project_id,
        search=search,
        include_archived=include_archived,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse(
        items=items,
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@dataset_builder_router.get(
    "/dashboard-fields",
    response_model=DashboardFieldsResponse,
    summary="Retrieve schema-aware fields, roles, aggregations, and filter operators",
)
def get_dataset_version_dashboard_fields(
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    cleaning_run_id: uuid.UUID | None = Query(default=None),
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DashboardFieldsResponse:
    res = DashboardBuilderService.get_dataset_fields(
        db,
        actor,
        settings,
        storage,
        dataset_id=dataset_id,
        version_id=version_id,
        cleaning_run_id=cleaning_run_id,
    )
    return DashboardFieldsResponse.model_validate(res)


@builder_catalog_router.get(
    "/widget-types",
    response_model=list[WidgetTypeMetadataItem],
    summary="List supported widget/chart types with defaults, grid bounds & presentation options",
)
def list_widget_type_catalog(
    include_schemas: bool = Query(default=False),
    actor: ActorIdentity = Depends(get_current_actor),
) -> list[WidgetTypeMetadataItem]:
    _require_active_actor(actor)
    items = DashboardBuilderService.get_widget_type_catalog(include_schemas=include_schemas)
    return [WidgetTypeMetadataItem.model_validate(item) for item in items]


@builder_catalog_router.get(
    "/widget-types/{widget_type}/schema",
    response_model=WidgetTypeMetadataItem,
    summary="Retrieve configuration JSON Schema and constraints for one widget or chart type",
)
def get_widget_type_schema(
    widget_type: str,
    actor: ActorIdentity = Depends(get_current_actor),
) -> WidgetTypeMetadataItem:
    _require_active_actor(actor)
    return WidgetTypeMetadataItem.model_validate(
        DashboardBuilderService.get_widget_type_schema(widget_type)
    )


@builder_catalog_router.get(
    "/theme-presets",
    summary="List built-in library-agnostic dashboard presentation presets",
)
def get_theme_presets(
    actor: ActorIdentity = Depends(get_current_actor),
) -> list[dict[str, Any]]:
    _require_active_actor(actor)
    return list_theme_presets()
