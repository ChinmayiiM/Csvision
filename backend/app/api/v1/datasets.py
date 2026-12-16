"""Dataset preview, CSV upload, dataset metadata, version, and job APIs."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from sqlalchemy.orm import Session

from app.api.deps import get_app_settings, get_current_actor, get_db, get_storage
from app.core.config import Settings
from app.models.enums import DatasetStatus, JobStatus
from app.repositories.dataset_lifecycle_repository import DatasetLifecycleRepository
from app.schemas.common import PaginatedResponse, PaginationMeta
from app.schemas.dataset import (
    ColumnSchemaResponse,
    CsvDiagnosticResponse,
    DatasetPreviewResponse,
    DatasetProcessingJobResponse,
    DatasetResponse,
    DatasetUploadResponse,
    DatasetVersionResponse,
)
from app.services.dataset_service import DatasetService
from app.services.permission_service import ActorIdentity
from app.storage.base import StorageBackend

project_datasets_router = APIRouter(prefix="/projects/{project_id}/datasets", tags=["Datasets"])
datasets_router = APIRouter(prefix="/datasets", tags=["Datasets"])
dataset_jobs_router = APIRouter(prefix="/dataset-jobs", tags=["Dataset Jobs"])


@project_datasets_router.post(
    "/preview",
    response_model=DatasetPreviewResponse,
    summary="Preview CSV format detection and inferred schema without persisting",
)
async def preview_csv(
    project_id: uuid.UUID,
    file: UploadFile = File(...),
    encoding: str | None = Form(default=None),
    delimiter: str | None = Form(default=None),
    has_header: bool | None = Form(default=None),
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
) -> DatasetPreviewResponse:
    result = await DatasetService.preview_csv(
        db,
        actor,
        settings,
        project_id,
        file,
        encoding=encoding,
        delimiter=delimiter,
        has_header=has_header,
    )
    return DatasetPreviewResponse(
        filename=result.filename,
        detected_encoding=result.detected_encoding,
        detected_delimiter=result.detected_delimiter,
        has_header=result.has_header,
        column_count=result.column_count,
        row_count_sampled=result.row_count_sampled,
        sample_rows=result.sample_rows,
        detected_schema=[
            ColumnSchemaResponse(
                name=col.name,
                inferred_type=col.inferred_type.value,
                confidence=col.confidence,
                nullable=col.nullable,
                is_identifier_like=col.is_identifier_like,
                date_format=col.date_format,
                notes=col.notes,
            )
            for col in result.schema
        ],
        warnings=[
            CsvDiagnosticResponse(
                code=w.code,
                message=w.message,
                row_number=w.row_number,
                column_name=w.column_name,
            )
            for w in result.warnings
        ],
        errors=[
            CsvDiagnosticResponse(
                code=e.code,
                message=e.message,
                row_number=e.row_number,
                column_name=e.column_name,
            )
            for e in result.errors
        ],
        can_import=result.can_import,
    )


@project_datasets_router.post(
    "/upload",
    response_model=DatasetUploadResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload and ingest a CSV file as a new dataset or dataset version",
)
async def upload_csv(
    project_id: uuid.UUID,
    file: UploadFile = File(...),
    name: str | None = Form(default=None),
    description: str | None = Form(default=None),
    dataset_id: uuid.UUID | None = Form(default=None),
    encoding: str | None = Form(default=None),
    delimiter: str | None = Form(default=None),
    has_header: bool | None = Form(default=None),
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DatasetUploadResponse:
    outcome = await DatasetService.upload_csv(
        db,
        actor,
        settings,
        storage,
        project_id,
        file,
        name=name,
        description=description,
        dataset_id=dataset_id,
        encoding=encoding,
        delimiter=delimiter,
        has_header=has_header,
    )
    return DatasetUploadResponse(
        dataset=DatasetResponse.model_validate(outcome.dataset),
        version=DatasetVersionResponse.model_validate(outcome.version),
        job=DatasetProcessingJobResponse.model_validate(outcome.job),
    )


@project_datasets_router.get(
    "",
    response_model=PaginatedResponse[DatasetResponse],
    summary="List datasets inside a project",
)
def list_project_datasets(
    project_id: uuid.UUID,
    status_filter: DatasetStatus | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None, max_length=150),
    sort_by: Literal["created_at", "name", "updated_at"] = Query(default="created_at"),
    sort_order: Literal["asc", "desc"] = Query(default="desc"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> PaginatedResponse[DatasetResponse]:
    items, total = DatasetService.list_datasets(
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
        items=[DatasetResponse.model_validate(item) for item in items],
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@datasets_router.get(
    "/{dataset_id}",
    response_model=DatasetResponse,
    summary="Retrieve dataset metadata",
)
def get_dataset(
    dataset_id: uuid.UUID,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> DatasetResponse:
    dataset = DatasetService.get_dataset(db, actor, dataset_id)
    return DatasetResponse.model_validate(dataset)


@datasets_router.get(
    "/{dataset_id}/versions",
    response_model=PaginatedResponse[DatasetVersionResponse],
    summary="List immutable versions for a dataset",
)
def list_dataset_versions(
    dataset_id: uuid.UUID,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> PaginatedResponse[DatasetVersionResponse]:
    items, total = DatasetService.list_versions(
        db,
        actor,
        dataset_id,
        limit=limit,
        offset=offset,
    )
    prof_map = (
        DatasetLifecycleRepository.list_profiles_for_versions(
            db,
            workspace_id=items[0].workspace_id,
            project_id=items[0].project_id,
            version_ids=[v.id for v in items],
        )
        if items
        else {}
    )
    serialized: list[DatasetVersionResponse] = []
    for item in items:
        dto = DatasetVersionResponse.model_validate(item)
        prof = prof_map.get(item.id)
        if prof is not None:
            dto.quality_summary = {
                "profile_id": str(prof.id),
                "status": prof.status.value,
                "issue_count": prof.issue_count,
                "missing_percentage": prof.missing_percentage,
            }
        serialized.append(dto)
    return PaginatedResponse(
        items=serialized,
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@datasets_router.get(
    "/{dataset_id}/versions/{version_id}",
    response_model=DatasetVersionResponse,
    summary="Retrieve dataset version metadata and inferred schema",
)
def get_dataset_version(
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> DatasetVersionResponse:
    version = DatasetService.get_version(db, actor, dataset_id, version_id)
    return DatasetVersionResponse.model_validate(version)


@datasets_router.get(
    "/{dataset_id}/jobs",
    response_model=PaginatedResponse[DatasetProcessingJobResponse],
    tags=["Dataset Jobs"],
    summary="List processing jobs for a dataset",
)
def list_dataset_jobs(
    dataset_id: uuid.UUID,
    status_filter: JobStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> PaginatedResponse[DatasetProcessingJobResponse]:
    items, total = DatasetService.list_jobs(
        db,
        actor,
        dataset_id,
        status=status_filter,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse(
        items=[DatasetProcessingJobResponse.model_validate(item) for item in items],
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@dataset_jobs_router.get(
    "/{job_id}",
    response_model=DatasetProcessingJobResponse,
    summary="Retrieve dataset processing job status",
)
def get_dataset_job(
    job_id: uuid.UUID,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> DatasetProcessingJobResponse:
    job = DatasetService.get_job(db, actor, job_id)
    return DatasetProcessingJobResponse.model_validate(job)
