"""Phase 9 REST APIs for dataset exports, dashboard exports, job tracking & audit history."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.api.deps import get_app_settings, get_current_actor, get_db, get_storage
from app.core.config import Settings
from app.models.enums import (
    ExportJobStatus,
    ExportSourceType,
    ReportAuditEventType,
)
from app.schemas.common import PaginatedResponse, PaginationMeta
from app.schemas.export_report import (
    DashboardExportRequest,
    DatasetExportPreviewResponse,
    DatasetExportRequest,
    ExportCleanupResponse,
    ExportJobResponse,
    ReportAuditEventResponse,
)
from app.services.export_service import ExportService
from app.services.permission_service import ActorIdentity
from app.storage.base import StorageBackend

dataset_exports_router = APIRouter(
    prefix="/datasets/{dataset_id}/exports",
    tags=["Exports & Reports"],
)
dashboard_exports_router = APIRouter(
    prefix="/dashboards/{dashboard_id}/exports",
    tags=["Exports & Reports"],
)
exports_router = APIRouter(
    prefix="/exports",
    tags=["Exports & Reports"],
)
project_exports_router = APIRouter(
    prefix="/projects/{project_id}",
    tags=["Exports & Reports"],
)


@dataset_exports_router.post(
    "/preview",
    response_model=DatasetExportPreviewResponse,
    summary="Validate dataset or analytical export configuration and estimate size/routing",
)
def preview_dataset_export(
    dataset_id: uuid.UUID,
    payload: DatasetExportRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DatasetExportPreviewResponse:
    res = ExportService.preview_dataset_export(db, actor, settings, storage, dataset_id, payload)
    return DatasetExportPreviewResponse.model_validate(res)


@dataset_exports_router.post(
    "",
    response_model=ExportJobResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Export raw CSV, filtered dataset rows, or Phase 5/4/8 analytical reports",
)
def create_dataset_export(
    dataset_id: uuid.UUID,
    payload: DatasetExportRequest,
    background_tasks: BackgroundTasks,
    request: Request,
    response: Response,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> ExportJobResponse:
    job, is_async = ExportService.request_dataset_export(
        db,
        actor,
        settings,
        storage,
        dataset_id,
        payload,
        background_tasks=background_tasks,
        runtime_status=getattr(request.app.state, "runtime_status", None),
    )
    if is_async:
        response.status_code = status.HTTP_202_ACCEPTED
    return ExportJobResponse.from_job(job)


@dashboard_exports_router.post(
    "",
    response_model=ExportJobResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Export a published or permitted draft dashboard to PDF, XLSX, or CSV",
)
def create_dashboard_export(
    dashboard_id: uuid.UUID,
    payload: DashboardExportRequest,
    background_tasks: BackgroundTasks,
    request: Request,
    response: Response,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> ExportJobResponse:
    job, is_async = ExportService.request_dashboard_export(
        db,
        actor,
        settings,
        storage,
        dashboard_id,
        payload,
        background_tasks=background_tasks,
        runtime_status=getattr(request.app.state, "runtime_status", None),
    )
    if is_async:
        response.status_code = status.HTTP_202_ACCEPTED
    return ExportJobResponse.from_job(job)


@exports_router.get(
    "/{export_id}",
    response_model=ExportJobResponse,
    summary="Inspect export job status, lineage metadata, and artifact availability",
)
def get_export_job(
    export_id: uuid.UUID,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> ExportJobResponse:
    job = ExportService.get_export_job(db, actor, export_id)
    return ExportJobResponse.from_job(job)


@exports_router.get(
    "/{export_id}/download",
    summary="Verify authorization, expiry, and SHA-256 checksum then stream export artifact",
)
def download_export_artifact(
    export_id: uuid.UUID,
    actor: ActorIdentity = Depends(get_current_actor),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    job, stream = ExportService.prepare_export_download(db, actor, storage, export_id)
    headers = {
        "Content-Disposition": f'attachment; filename="{job.output_filename}"',
        "X-Artifact-Checksum-SHA256": job.artifact_checksum_sha256 or "",
        "Cache-Control": "no-store",
        "Pragma": "no-cache",
        "X-Content-Type-Options": "nosniff",
    }
    return StreamingResponse(stream, media_type=job.content_type, headers=headers)


@exports_router.post(
    "/{export_id}/cancel",
    response_model=ExportJobResponse,
    summary="Cancel a queued or running export job cleanly",
)
def cancel_export_job(
    export_id: uuid.UUID,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> ExportJobResponse:
    job = ExportService.cancel_export_job(db, actor, export_id)
    return ExportJobResponse.from_job(job)


@project_exports_router.get(
    "/exports",
    response_model=PaginatedResponse[ExportJobResponse],
    summary="List export jobs within a project respecting role snapshot boundaries",
)
def list_project_exports(
    project_id: uuid.UUID,
    export_type: ExportSourceType | None = Query(default=None),
    status_filter: ExportJobStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> PaginatedResponse[ExportJobResponse]:
    items, total = ExportService.list_project_exports(
        db,
        actor,
        project_id,
        export_type=export_type,
        status_filter=status_filter,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse(
        items=[ExportJobResponse.from_job(item) for item in items],
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@project_exports_router.post(
    "/exports/cleanup-expired",
    response_model=ExportCleanupResponse,
    summary="Delete expired export artifacts from storage and transition job records to EXPIRED",
)
def cleanup_expired_exports(
    project_id: uuid.UUID,
    actor: ActorIdentity = Depends(get_current_actor),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> ExportCleanupResponse:
    res = ExportService.cleanup_expired_exports(db, actor, storage, project_id)
    return ExportCleanupResponse.model_validate(res)


@project_exports_router.get(
    "/report-audit-events",
    response_model=PaginatedResponse[ReportAuditEventResponse],
    summary="List append-only export and dashboard sharing audit logs (ADMIN/OWNER only)",
)
def list_project_report_audit_events(
    project_id: uuid.UUID,
    event_type: ReportAuditEventType | None = Query(default=None),
    dashboard_id: uuid.UUID | None = Query(default=None),
    dataset_id: uuid.UUID | None = Query(default=None),
    export_job_id: uuid.UUID | None = Query(default=None),
    share_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> PaginatedResponse[ReportAuditEventResponse]:
    items, total = ExportService.list_audit_events(
        db,
        actor,
        project_id,
        event_type=event_type,
        dashboard_id=dashboard_id,
        dataset_id=dataset_id,
        export_job_id=export_job_id,
        share_id=share_id,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse(
        items=[ReportAuditEventResponse.model_validate(item) for item in items],
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
    )
