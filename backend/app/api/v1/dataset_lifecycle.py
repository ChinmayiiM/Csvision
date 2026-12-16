"""Phase 8 Dataset Versioning, Lifecycle Transitions, Lineage, Dependency & Audit REST APIs."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Body, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_app_settings, get_current_actor, get_db, get_storage
from app.core.config import Settings
from app.models.enums import LifecycleEventType
from app.schemas.common import PaginatedResponse, PaginationMeta
from app.schemas.dashboard import DashboardDetailResponse
from app.schemas.dataset import DatasetVersionResponse
from app.schemas.dataset_lifecycle import (
    ActiveVersionResponse,
    DatasetArchiveRequest,
    DatasetArchiveResponse,
    DatasetDeleteResponse,
    DatasetDependenciesResponse,
    DatasetLifecycleEventResponse,
    DatasetRestoreRequest,
    DatasetRestoreResponse,
    DatasetRetentionEvaluationResponse,
    DraftSourceRebindRequest,
    VersionArchiveRequest,
    VersionComparisonResponse,
    VersionLineageResponse,
    VersionPromotionRequest,
    VersionRollbackRequest,
    VersionTransitionResponse,
)
from app.services.dataset_comparison_service import compare_dataset_versions
from app.services.dataset_lifecycle_service import DatasetLifecycleService
from app.services.permission_service import ActorIdentity
from app.storage.base import StorageBackend

# Mounted BEFORE datasets_router so literal `/versions/compare` resolves ahead of `{version_id}`.
dataset_lifecycle_router = APIRouter(prefix="/datasets", tags=["Dataset Lifecycle"])
dashboard_rebind_router = APIRouter(prefix="/dashboards", tags=["Dashboard Lifecycle"])


@dataset_lifecycle_router.get(
    "/{dataset_id}/versions/compare",
    response_model=VersionComparisonResponse,
    summary="Compare structural schema, statistics, quality & lineage between versions",
)
def compare_versions(
    dataset_id: uuid.UUID,
    source_version_id: uuid.UUID = Query(...),
    target_version_id: uuid.UUID = Query(...),
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
) -> VersionComparisonResponse:
    res = compare_dataset_versions(
        db,
        actor,
        settings,
        dataset_id=dataset_id,
        source_version_id=source_version_id,
        target_version_id=target_version_id,
    )
    return VersionComparisonResponse.model_validate(res)


@dataset_lifecycle_router.get(
    "/{dataset_id}/active-version",
    response_model=ActiveVersionResponse,
    summary="Retrieve active version state and prior activation history for a dataset",
)
def get_active_version(
    dataset_id: uuid.UUID,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> ActiveVersionResponse:
    res = DatasetLifecycleService.get_active_version(db, actor, dataset_id)
    return ActiveVersionResponse.model_validate(res)


@dataset_lifecycle_router.post(
    "/{dataset_id}/versions/{version_id}/promote",
    response_model=VersionTransitionResponse,
    summary="Validate and atomically promote an eligible dataset version to ACTIVE",
)
def promote_dataset_version(
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    payload: VersionPromotionRequest = Body(default_factory=VersionPromotionRequest),
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> VersionTransitionResponse:
    res = DatasetLifecycleService.promote_version(
        db, actor, settings, storage, dataset_id, version_id, payload
    )
    return VersionTransitionResponse.model_validate(res)


@dataset_lifecycle_router.post(
    "/{dataset_id}/rollback",
    response_model=VersionTransitionResponse,
    summary="Atomically roll back active version pointer to an eligible historical version",
)
def rollback_dataset_version(
    dataset_id: uuid.UUID,
    payload: VersionRollbackRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> VersionTransitionResponse:
    res = DatasetLifecycleService.rollback_version(
        db, actor, settings, storage, dataset_id, payload
    )
    return VersionTransitionResponse.model_validate(res)


@dataset_lifecycle_router.post(
    "/{dataset_id}/versions/{version_id}/archive",
    response_model=DatasetVersionResponse,
    summary="Archive an inactive, unreferenced historical dataset version cleanly",
)
def archive_dataset_version(
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    payload: VersionArchiveRequest = Body(default_factory=VersionArchiveRequest),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> DatasetVersionResponse:
    ver = DatasetLifecycleService.archive_version(db, actor, dataset_id, version_id, payload)
    return DatasetVersionResponse.model_validate(ver)


@dataset_lifecycle_router.get(
    "/{dataset_id}/versions/{version_id}/lineage",
    response_model=VersionLineageResponse,
    summary="Retrieve full processing, cleaning, profiling, analytics & dashboard lineage",
)
def get_version_lineage(
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> VersionLineageResponse:
    res = DatasetLifecycleService.get_version_lineage(db, actor, dataset_id, version_id)
    return VersionLineageResponse.model_validate(res)


@dataset_lifecycle_router.get(
    "/{dataset_id}/dependencies",
    response_model=DatasetDependenciesResponse,
    summary="Inspect dashboards, published revisions, cleaning runs & analytics bound to dataset",
)
def get_dataset_dependencies(
    dataset_id: uuid.UUID,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> DatasetDependenciesResponse:
    res = DatasetLifecycleService.get_dependencies(db, actor, dataset_id, version_id=None)
    return DatasetDependenciesResponse.model_validate(res)


@dataset_lifecycle_router.get(
    "/{dataset_id}/versions/{version_id}/dependencies",
    response_model=DatasetDependenciesResponse,
    summary="Inspect dashboards, published revisions, cleaning & analytics bound to one version",
)
def get_version_dependencies(
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> DatasetDependenciesResponse:
    res = DatasetLifecycleService.get_dependencies(db, actor, dataset_id, version_id=version_id)
    return DatasetDependenciesResponse.model_validate(res)


@dataset_lifecycle_router.post(
    "/{dataset_id}/archive",
    response_model=DatasetArchiveResponse,
    summary="Archive dataset while preserving artifacts, active version pointer & snapshots",
)
def archive_dataset(
    dataset_id: uuid.UUID,
    payload: DatasetArchiveRequest = Body(default_factory=DatasetArchiveRequest),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> DatasetArchiveResponse:
    res = DatasetLifecycleService.archive_dataset(db, actor, dataset_id, payload)
    return DatasetArchiveResponse.model_validate(res)


@dataset_lifecycle_router.post(
    "/{dataset_id}/restore",
    response_model=DatasetRestoreResponse,
    summary="Restore an archived dataset and revalidate its active version artifacts",
)
def restore_dataset(
    dataset_id: uuid.UUID,
    payload: DatasetRestoreRequest = Body(default_factory=DatasetRestoreRequest),
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DatasetRestoreResponse:
    res = DatasetLifecycleService.restore_dataset(db, actor, settings, storage, dataset_id, payload)
    return DatasetRestoreResponse.model_validate(res)


@dataset_lifecycle_router.post(
    "/{dataset_id}/retention/evaluate",
    response_model=DatasetRetentionEvaluationResponse,
    summary="Evaluate safe-deletion eligibility and retention blockers without modifying data",
)
def evaluate_dataset_retention(
    dataset_id: uuid.UUID,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
) -> DatasetRetentionEvaluationResponse:
    res = DatasetLifecycleService.evaluate_retention(db, actor, settings, dataset_id)
    return DatasetRetentionEvaluationResponse.model_validate(res)


@dataset_lifecycle_router.delete(
    "/{dataset_id}",
    response_model=DatasetDeleteResponse,
    summary="Protected deletion endpoint respecting retention policy & dependent lineage",
)
def delete_dataset(
    dataset_id: uuid.UUID,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
) -> DatasetDeleteResponse:
    res = DatasetLifecycleService.delete_dataset(db, actor, settings, dataset_id)
    return DatasetDeleteResponse.model_validate(res)


@dataset_lifecycle_router.get(
    "/{dataset_id}/lifecycle-events",
    response_model=PaginatedResponse[DatasetLifecycleEventResponse],
    summary="List paginated immutable lifecycle audit events for a dataset",
)
def list_dataset_lifecycle_events(
    dataset_id: uuid.UUID,
    event_type: LifecycleEventType | None = Query(default=None),
    version_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> PaginatedResponse[DatasetLifecycleEventResponse]:
    items, total = DatasetLifecycleService.list_lifecycle_events(
        db,
        actor,
        dataset_id,
        event_type=event_type,
        version_id=version_id,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse(
        items=[DatasetLifecycleEventResponse.model_validate(item) for item in items],
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@dashboard_rebind_router.post(
    "/{dashboard_id}/rebind-sources",
    response_model=DashboardDetailResponse,
    summary="Explicitly rebind draft dashboard widgets to another dataset version cleanly",
)
def rebind_dashboard_draft_sources(
    dashboard_id: uuid.UUID,
    payload: DraftSourceRebindRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DashboardDetailResponse:
    res = DatasetLifecycleService.rebind_draft_dashboard_sources(
        db, actor, settings, storage, dashboard_id, payload
    )
    return DashboardDetailResponse.model_validate(res)
