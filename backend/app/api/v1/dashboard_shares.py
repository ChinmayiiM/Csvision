"""Phase 9 REST APIs for capability-based dashboard share management & public read access."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_app_settings, get_current_actor, get_db, get_storage
from app.core.config import Settings
from app.models.enums import DashboardShareStatus
from app.schemas.common import PaginatedResponse, PaginationMeta
from app.schemas.dashboard_share import (
    DashboardShareCreatedResponse,
    DashboardShareCreateRequest,
    DashboardShareSummaryResponse,
    PublicSharedDashboardResponse,
    PublicShareExportRequest,
)
from app.services.dashboard_share_service import DashboardShareService
from app.services.permission_service import ActorIdentity
from app.storage.base import StorageBackend

shares_admin_router = APIRouter(
    prefix="/dashboards/{dashboard_id}/shares",
    tags=["Dashboard Sharing"],
)
public_shared_router = APIRouter(
    prefix="/shared/dashboards",
    tags=["Public Shared Dashboards"],
)


def _client_rate_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@shares_admin_router.post(
    "",
    response_model=DashboardShareCreatedResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a revocable, published-revision-pinned share link (ADMIN/OWNER only)",
)
def create_dashboard_share(
    dashboard_id: uuid.UUID,
    payload: DashboardShareCreateRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
) -> DashboardShareCreatedResponse:
    res = DashboardShareService.create_share(db, actor, settings, dashboard_id, payload)
    return DashboardShareCreatedResponse.model_validate(res)


@shares_admin_router.get(
    "",
    response_model=PaginatedResponse[DashboardShareSummaryResponse],
    summary="List dashboard share links without exposing raw tokens (ADMIN/OWNER only)",
)
def list_dashboard_shares(
    dashboard_id: uuid.UUID,
    status_filter: DashboardShareStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> PaginatedResponse[DashboardShareSummaryResponse]:
    items, total = DashboardShareService.list_shares(
        db, actor, dashboard_id, status_filter=status_filter, limit=limit, offset=offset
    )
    return PaginatedResponse(
        items=[DashboardShareSummaryResponse.model_validate(item) for item in items],
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@shares_admin_router.get(
    "/{share_id}",
    response_model=DashboardShareSummaryResponse,
    summary="Inspect share link metadata and usage counters (ADMIN/OWNER only)",
)
def get_dashboard_share(
    dashboard_id: uuid.UUID,
    share_id: uuid.UUID,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> DashboardShareSummaryResponse:
    share = DashboardShareService.get_share(db, actor, dashboard_id, share_id)
    return DashboardShareSummaryResponse.model_validate(share)


@shares_admin_router.post(
    "/{share_id}/revoke",
    response_model=DashboardShareSummaryResponse,
    summary="Immediately revoke a dashboard share link (ADMIN/OWNER only)",
)
def revoke_dashboard_share(
    dashboard_id: uuid.UUID,
    share_id: uuid.UUID,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> DashboardShareSummaryResponse:
    share = DashboardShareService.revoke_share(db, actor, dashboard_id, share_id)
    return DashboardShareSummaryResponse.model_validate(share)


@public_shared_router.get(
    "/{token}",
    response_model=PublicSharedDashboardResponse,
    summary="Read-only capability-token endpoint serving a pinned published dashboard revision",
)
def get_public_shared_dashboard(
    token: str,
    request: Request,
    filters: str | None = Query(default=None),
    dashboard_filters: str | None = Query(default=None),
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> PublicSharedDashboardResponse:
    res = DashboardShareService.get_public_shared_dashboard(
        db,
        settings,
        storage,
        raw_token=token,
        client_key=_client_rate_key(request),
        filters_json=filters,
        dashboard_filters_json=dashboard_filters,
    )
    return PublicSharedDashboardResponse.model_validate(res)


@public_shared_router.post(
    "/{token}/export",
    summary="Export pinned published shared dashboard when share explicitly permits exports",
)
def export_public_shared_dashboard(
    token: str,
    payload: PublicShareExportRequest,
    request: Request,
    settings: Settings = Depends(get_app_settings),
    storage: StorageBackend = Depends(get_storage),
    db: Session = Depends(get_db),
) -> Response:
    content, media_type, filename = DashboardShareService.export_public_shared_dashboard(
        db,
        settings,
        storage,
        raw_token=token,
        client_key=_client_rate_key(request),
        request=payload,
    )
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
            "Pragma": "no-cache",
            "X-Content-Type-Options": "nosniff",
        },
    )
