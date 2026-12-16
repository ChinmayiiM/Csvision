"""Dataset profiling and data quality inspection APIs."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_app_settings, get_current_actor, get_db, get_storage
from app.core.config import Settings
from app.models.enums import QualitySeverity
from app.schemas.common import PaginatedResponse, PaginationMeta
from app.schemas.profiling import (
    ColumnProfileResponse,
    DatasetProfileResponse,
    QualityIssueResponse,
    QualityReportResponse,
    QualitySummaryMeta,
)
from app.services.permission_service import ActorIdentity
from app.services.profiling_service import ProfilingService
from app.storage.base import StorageBackend

router = APIRouter(
    prefix="/datasets/{dataset_id}/versions/{version_id}",
    tags=["Profiling & Quality"],
)


@router.post(
    "/profile",
    response_model=DatasetProfileResponse,
    summary="Compute or retrieve dataset version profile and data quality report",
)
def profile_dataset_version(
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    force: bool = Query(default=False),
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> DatasetProfileResponse:
    profile = ProfilingService.run_profile(
        db,
        actor,
        settings,
        storage,
        dataset_id,
        version_id,
        force=force,
    )
    return DatasetProfileResponse.model_validate(profile)


@router.get(
    "/profile",
    response_model=DatasetProfileResponse,
    summary="Retrieve the latest completed profile for a dataset version",
)
def get_dataset_version_profile(
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> DatasetProfileResponse:
    profile = ProfilingService.get_profile(db, actor, dataset_id, version_id)
    return DatasetProfileResponse.model_validate(profile)


@router.get(
    "/quality",
    response_model=QualityReportResponse,
    summary="Retrieve paginated quality summary and issues for a dataset version",
)
def get_dataset_version_quality(
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    severity: QualitySeverity | None = Query(default=None),
    category: str | None = Query(default=None, max_length=64),
    column_name: str | None = Query(default=None, max_length=255),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> QualityReportResponse:
    profile, issues, total = ProfilingService.get_quality_issues(
        db,
        actor,
        dataset_id,
        version_id,
        severity=severity.value if severity else None,
        category=category,
        column_name=column_name,
        limit=limit,
        offset=offset,
    )
    severity_counts: dict[str, int] = {}
    for issue in profile.quality_issues or []:
        sev = str(issue.get("severity", "INFO"))
        severity_counts[sev] = severity_counts.get(sev, 0) + 1

    return QualityReportResponse(
        dataset_id=profile.dataset_id,
        dataset_version_id=profile.dataset_version_id,
        profile_id=profile.id,
        total_rows=profile.total_rows,
        total_columns=profile.total_columns,
        issues=[QualityIssueResponse.model_validate(item) for item in issues],
        meta=QualitySummaryMeta(
            total=total,
            limit=limit,
            offset=offset,
            columns_with_issues=profile.columns_with_issues,
            severity_counts=severity_counts,
        ),
    )


@router.get(
    "/quality/{issue_code}",
    response_model=PaginatedResponse[QualityIssueResponse],
    summary="Retrieve quality issue occurrences matching a specific issue code",
)
def get_quality_issue_details(
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    issue_code: str,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> PaginatedResponse[QualityIssueResponse]:
    _profile, issues, total = ProfilingService.get_quality_issues(
        db,
        actor,
        dataset_id,
        version_id,
        issue_code=issue_code.strip().upper(),
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse(
        items=[QualityIssueResponse.model_validate(item) for item in issues],
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@router.get(
    "/columns/{column_name}/profile",
    response_model=ColumnProfileResponse,
    summary="Retrieve detailed column-level statistics",
)
def get_column_profile(
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    column_name: str,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> ColumnProfileResponse:
    col = ProfilingService.get_column_profile(
        db,
        actor,
        dataset_id,
        version_id,
        column_name,
    )
    return ColumnProfileResponse.model_validate(col)
