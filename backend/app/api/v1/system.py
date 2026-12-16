"""Platform foundation system metadata endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import get_app_settings
from app.core.config import Settings
from app.schemas.system import SystemInfoResponse
from app.services.health_service import get_system_info

router = APIRouter(prefix="/system", tags=["System"])


@router.get(
    "/info",
    response_model=SystemInfoResponse,
    summary="Platform architecture and phase status",
    description="Returns non-sensitive platform capabilities, hierarchy, and roadmap phase status.",
)
def system_info(
    settings: Settings = Depends(get_app_settings),
) -> SystemInfoResponse:
    """Return foundation architecture metadata."""
    return get_system_info(settings)
