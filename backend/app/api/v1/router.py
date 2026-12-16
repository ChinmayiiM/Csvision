"""API v1 router registry."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1.analytics import dataset_analytics_router, version_analytics_router
from app.api.v1.auth import router as auth_router
from app.api.v1.cleaning import cleaning_runs_router, version_cleaning_router
from app.api.v1.dashboard_builder import (
    builder_catalog_router,
    dataset_builder_router,
    project_builder_router,
)
from app.api.v1.dashboard_shares import public_shared_router, shares_admin_router
from app.api.v1.dashboards import dashboards_router, project_dashboards_router
from app.api.v1.dataset_lifecycle import (
    dashboard_rebind_router,
    dataset_lifecycle_router,
)
from app.api.v1.datasets import (
    dataset_jobs_router,
    datasets_router,
    project_datasets_router,
)
from app.api.v1.exports import (
    dashboard_exports_router,
    dataset_exports_router,
    exports_router,
    project_exports_router,
)
from app.api.v1.health import v1_health_router
from app.api.v1.notifications import router as notifications_router
from app.api.v1.profiling import router as profiling_router
from app.api.v1.projects import router as projects_router
from app.api.v1.system import router as system_router
from app.api.v1.tasks import router as tasks_router
from app.api.v1.workspaces import router as workspaces_router

api_v1_router = APIRouter()
api_v1_router.include_router(v1_health_router)
api_v1_router.include_router(system_router)
api_v1_router.include_router(auth_router)
api_v1_router.include_router(workspaces_router)
api_v1_router.include_router(projects_router)
api_v1_router.include_router(project_datasets_router)
api_v1_router.include_router(dataset_lifecycle_router)
api_v1_router.include_router(datasets_router)
api_v1_router.include_router(dataset_jobs_router)
api_v1_router.include_router(profiling_router)
api_v1_router.include_router(version_cleaning_router)
api_v1_router.include_router(cleaning_runs_router)
api_v1_router.include_router(version_analytics_router)
api_v1_router.include_router(dataset_analytics_router)
api_v1_router.include_router(project_dashboards_router)
api_v1_router.include_router(dashboard_rebind_router)
api_v1_router.include_router(dashboards_router)
api_v1_router.include_router(project_builder_router)
api_v1_router.include_router(dataset_builder_router)
api_v1_router.include_router(builder_catalog_router)
api_v1_router.include_router(dataset_exports_router)
api_v1_router.include_router(dashboard_exports_router)
api_v1_router.include_router(exports_router)
api_v1_router.include_router(project_exports_router)
api_v1_router.include_router(shares_admin_router)
api_v1_router.include_router(public_shared_router)
api_v1_router.include_router(tasks_router)
api_v1_router.include_router(notifications_router)
