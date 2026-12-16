"""Non-destructive cleaning preview, execution, and run inspection APIs."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_app_settings, get_current_actor, get_db, get_storage
from app.core.config import Settings
from app.models.enums import CleaningRunStatus
from app.schemas.cleaning import (
    CleaningPreviewResponse,
    CleaningRequest,
    CleaningRunSampleResponse,
    CleaningSummaryResponse,
    DatasetCleaningRunResponse,
)
from app.schemas.common import PaginatedResponse, PaginationMeta
from app.services.cleaning_service import CleaningService
from app.services.permission_service import ActorIdentity
from app.storage.base import StorageBackend

version_cleaning_router = APIRouter(
    prefix="/datasets/{dataset_id}/versions/{version_id}/cleaning",
    tags=["Cleaning"],
)
cleaning_runs_router = APIRouter(
    prefix="/datasets/{dataset_id}/cleaning-runs",
    tags=["Cleaning"],
)


@version_cleaning_router.post(
    "/preview",
    response_model=CleaningPreviewResponse,
    summary="Preview ordered cleaning operations without persisting derived output",
)
def preview_cleaning(
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    payload: CleaningRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> CleaningPreviewResponse:
    result = CleaningService.preview_cleaning(
        db,
        actor,
        settings,
        storage,
        dataset_id,
        version_id,
        payload,
    )
    return CleaningPreviewResponse.model_validate(result)


@version_cleaning_router.post(
    "/apply",
    response_model=DatasetCleaningRunResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Apply validated cleaning operations and persist separate Parquet artifact",
)
def apply_cleaning(
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    payload: CleaningRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DatasetCleaningRunResponse:
    run = CleaningService.apply_cleaning(
        db,
        actor,
        settings,
        storage,
        dataset_id,
        version_id,
        payload,
    )
    return DatasetCleaningRunResponse.model_validate(run)


@cleaning_runs_router.get(
    "",
    response_model=PaginatedResponse[DatasetCleaningRunResponse],
    summary="List cleaning runs for a dataset",
)
def list_cleaning_runs(
    dataset_id: uuid.UUID,
    source_version_id: uuid.UUID | None = Query(default=None),
    status_filter: CleaningRunStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> PaginatedResponse[DatasetCleaningRunResponse]:
    items, total = CleaningService.list_cleaning_runs(
        db,
        actor,
        dataset_id,
        source_version_id=source_version_id,
        status=status_filter,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse(
        items=[DatasetCleaningRunResponse.model_validate(item) for item in items],
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@cleaning_runs_router.get(
    "/{run_id}",
    response_model=DatasetCleaningRunResponse,
    summary="Retrieve details for a specific cleaning run",
)
def get_cleaning_run(
    dataset_id: uuid.UUID,
    run_id: uuid.UUID,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> DatasetCleaningRunResponse:
    run = CleaningService.get_cleaning_run(db, actor, dataset_id, run_id)
    return DatasetCleaningRunResponse.model_validate(run)


@cleaning_runs_router.get(
    "/{run_id}/summary",
    response_model=CleaningSummaryResponse,
    summary="Retrieve cleaning summary metrics for a specific cleaning run",
)
def get_cleaning_run_summary(
    dataset_id: uuid.UUID,
    run_id: uuid.UUID,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> CleaningSummaryResponse:
    run = CleaningService.get_cleaning_run(db, actor, dataset_id, run_id)
    return CleaningSummaryResponse.model_validate(run.cleaning_summary or {})


@cleaning_runs_router.get(
    "/{run_id}/rows",
    response_model=CleaningRunSampleResponse,
    summary="Read bounded paginated rows from a completed cleaned Parquet artifact",
)
def get_cleaning_run_rows(
    dataset_id: uuid.UUID,
    run_id: uuid.UUID,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> CleaningRunSampleResponse:
    payload = CleaningService.get_cleaning_run_rows(
        db,
        actor,
        settings,
        storage,
        dataset_id,
        run_id,
        limit=limit,
        offset=offset,
    )
    return CleaningRunSampleResponse.model_validate(payload)
