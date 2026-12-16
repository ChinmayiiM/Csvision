"""Health and readiness probe endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.deps import get_app_settings, get_db, get_storage
from app.core.config import Settings
from app.core.runtime_status import RuntimeStatusRegistry, get_default_runtime_status
from app.schemas.system import (
    ApiHealthResponse,
    HealthResponse,
    OperationalDiagnosticsResponse,
    ReadinessResponse,
)
from app.services.health_service import (
    get_api_health_status,
    get_liveness_status,
    get_operational_diagnostics,
    get_readiness_status,
)
from app.storage.base import StorageBackend

router = APIRouter(tags=["Health"])
v1_health_router = APIRouter(tags=["Health"])


def _get_runtime_status(request: Request) -> RuntimeStatusRegistry:
    return getattr(request.app.state, "runtime_status", None) or get_default_runtime_status()


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Service liveness probe",
    description="Returns basic service liveness metadata without querying external dependencies.",
)
def liveness_probe(
    settings: Settings = Depends(get_app_settings),
) -> HealthResponse:
    """Check whether the API process is alive."""
    return get_liveness_status(settings)


@router.get(
    "/health/ready",
    response_model=ReadinessResponse,
    responses={
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ReadinessResponse,
            "description": "One or more backing dependencies are unavailable.",
        }
    },
    summary="Service readiness probe",
    description="Verifies PostgreSQL connectivity, schema/migration status, and storage health.",
)
def readiness_probe(
    request: Request,
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
) -> ReadinessResponse | JSONResponse:
    """Check whether the API is ready to serve requests."""
    payload, is_ready = get_readiness_status(
        settings, db, storage, runtime_status=_get_runtime_status(request)
    )
    if is_ready:
        return payload
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content=payload.model_dump(mode="json"),
    )


@v1_health_router.get(
    "/health",
    response_model=ApiHealthResponse,
    summary="Versioned application and database health check",
    description="Reports application, database, storage, and subsystem operational diagnostics.",
)
def api_v1_health(
    request: Request,
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
) -> ApiHealthResponse:
    """Return application and backing dependency health separately."""
    return get_api_health_status(settings, db, storage, runtime_status=_get_runtime_status(request))


@v1_health_router.get(
    "/health/diagnostics",
    response_model=OperationalDiagnosticsResponse,
    summary="Centralized non-sensitive operational diagnostics",
    description=(
        "Reports healthy / degraded / unavailable status separately across API, database, "
        "migrations, schema, storage, background workers, exports, task reminder worker, "
        "and notification subsystem."
    ),
)
def api_v1_health_diagnostics(
    request: Request,
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
) -> OperationalDiagnosticsResponse:
    """Return detailed non-sensitive diagnostics for operators and status consoles."""
    return get_operational_diagnostics(
        settings, db, storage, runtime_status=_get_runtime_status(request)
    )
