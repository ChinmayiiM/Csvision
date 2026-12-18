"""Integration tests for health, readiness, and system metadata APIs."""

from __future__ import annotations

from app.api.deps import get_db, get_storage
from app.core.config import Settings
from app.main import create_app
from app.storage.base import StorageHealthStatus
from app.storage.local import LocalFilesystemStorage
from fastapi.testclient import TestClient


def test_liveness_endpoint(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["service"] == "Csvision – Multi-Project CSV & Workflow Platform"
    assert data["version"] == "0.1.0"
    assert data["environment"] == "test"
    assert "timestamp" in data


def test_readiness_endpoint_healthy(client: TestClient) -> None:
    response = client.get("/health/ready")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ready"
    assert data["checks"]["database"]["status"] == "healthy"
    assert isinstance(data["checks"]["database"]["latency_ms"], float)
    assert data["checks"]["storage"]["status"] == "healthy"
    assert data["checks"]["storage"]["metadata"]["backend"] == "local"


def test_readiness_endpoint_returns_503_when_database_unhealthy(test_settings: Settings) -> None:
    class _FailingSession:
        def execute(self, *_args, **_kwargs) -> None:
            raise RuntimeError("secret-db-password@internal-host connection refused")

        def close(self) -> None:
            return None

    app = create_app(settings_override=test_settings)
    app.dependency_overrides[get_db] = lambda: _FailingSession()

    with TestClient(app) as degraded_client:
        response = degraded_client.get("/health/ready")

    assert response.status_code == 503
    data = response.json()
    assert data["status"] == "degraded"
    assert data["checks"]["database"]["status"] == "unhealthy"
    assert "secret-db-password" not in (data["checks"]["database"]["detail"] or "")
    assert data["checks"]["storage"]["status"] == "healthy"


def test_readiness_endpoint_returns_503_when_storage_unhealthy(
    test_settings: Settings, tmp_path
) -> None:
    class _FailingStorage(LocalFilesystemStorage):
        def healthcheck(self) -> StorageHealthStatus:
            return StorageHealthStatus(
                healthy=False,
                backend="local",
                root_location=str(tmp_path),
                detail="Disk read-only",
            )

    app = create_app(settings_override=test_settings)
    app.dependency_overrides[get_storage] = lambda: _FailingStorage(tmp_path)

    with TestClient(app) as degraded_client:
        response = degraded_client.get("/health/ready")

    assert response.status_code == 503
    data = response.json()
    assert data["status"] == "degraded"
    assert data["checks"]["database"]["status"] == "healthy"
    assert data["checks"]["storage"]["status"] == "unhealthy"
    assert data["checks"]["storage"]["detail"] == "Disk read-only"


def test_api_v1_health_reports_application_and_database_separately(client: TestClient) -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["application"]["status"] == "healthy"
    assert data["application"]["service"] == "Csvision – Multi-Project CSV & Workflow Platform"
    assert data["database"]["status"] == "healthy"
    assert isinstance(data["database"]["latency_ms"], float)
    assert data["storage"]["status"] == "healthy"
    assert data["storage"]["metadata"]["backend"] == "local"


def test_api_v1_health_reports_degraded_database_without_leaking_secrets(
    test_settings: Settings,
) -> None:
    class _FailingSession:
        def execute(self, *_args, **_kwargs) -> None:
            raise RuntimeError("secret-db-password@internal-host connection refused")

        def close(self) -> None:
            return None

    app = create_app(settings_override=test_settings)
    app.dependency_overrides[get_db] = lambda: _FailingSession()

    with TestClient(app) as degraded_client:
        response = degraded_client.get("/api/v1/health")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "degraded"
    assert data["application"]["status"] == "healthy"
    assert data["database"]["status"] == "unhealthy"
    assert "secret-db-password" not in (data["database"]["detail"] or "")


def test_system_info_and_openapi_endpoints(client: TestClient) -> None:
    response = client.get("/api/v1/system/info")
    assert response.status_code == 200
    data = response.json()
    assert data["active_phase"] == 10
    assert data["storage_backend"] == "local"
    assert len(data["roadmap"]) == 12
    assert all(item["status"] == "completed" for item in data["roadmap"][:10])
    assert all(item["status"] == "planned" for item in data["roadmap"][10:])

    openapi_res = client.get("/api/v1/openapi.json")
    assert openapi_res.status_code == 200
    paths = openapi_res.json()["paths"]
    assert "/health" in paths
    assert "/health/ready" in paths
    assert "/api/v1/health" in paths
    assert "/api/v1/system/info" in paths
    assert "/api/v1/workspaces" in paths
    assert "/api/v1/projects/{project_id}" in paths
    assert "/api/v1/projects/{project_id}/datasets/upload" in paths
    assert "/api/v1/projects/{project_id}/datasets/preview" in paths
    assert "/api/v1/datasets/{dataset_id}/versions/{version_id}/profile" in paths
    assert "/api/v1/datasets/{dataset_id}/versions/{version_id}/analytics/auto" in paths
    assert "/api/v1/datasets/{dataset_id}/versions/{version_id}/analytics/aggregate" in paths
    assert "/api/v1/datasets/{dataset_id}/analytics/history" in paths
    assert "/api/v1/datasets/{dataset_id}/versions/{version_id}/quality" in paths
    assert "/api/v1/projects/{project_id}/dashboard-builder/metadata" in paths
    assert "/api/v1/datasets/{dataset_id}/versions/{version_id}/dashboard-fields" in paths
    assert "/api/v1/dashboard-builder/widget-types" in paths
    assert "/api/v1/dashboards/{dashboard_id}/configuration/validate" in paths
    assert "/api/v1/dashboards/{dashboard_id}/configuration" in paths
    assert "/api/v1/dashboards/{dashboard_id}/interactions/execute" in paths
    assert "/api/v1/datasets/{dataset_id}/active-version" in paths
    assert "/api/v1/datasets/{dataset_id}/versions/compare" in paths
    assert "/api/v1/datasets/{dataset_id}/versions/{version_id}/promote" in paths
    assert "/api/v1/datasets/{dataset_id}/rollback" in paths
    assert "/api/v1/datasets/{dataset_id}/versions/{version_id}/lineage" in paths
    assert "/api/v1/datasets/{dataset_id}/dependencies" in paths
    assert "/api/v1/datasets/{dataset_id}/archive" in paths
    assert "/api/v1/datasets/{dataset_id}/restore" in paths
    assert "/api/v1/datasets/{dataset_id}/lifecycle-events" in paths
    assert "/api/v1/dashboards/{dashboard_id}/rebind-sources" in paths
    assert "/api/v1/datasets/{dataset_id}/versions/{version_id}/cleaning/preview" in paths
    assert "/api/v1/datasets/{dataset_id}/versions/{version_id}/cleaning/apply" in paths
    assert "/api/v1/datasets/{dataset_id}/cleaning-runs" in paths
    assert "/api/v1/projects/{project_id}/dashboards/generate" in paths
    assert "/api/v1/projects/{project_id}/dashboards/recommend" in paths
    assert "/api/v1/projects/{project_id}/dashboards/preview" in paths
    assert "/api/v1/dashboards/{dashboard_id}" in paths
    assert "/api/v1/dashboards/{dashboard_id}/unpublish" in paths
    assert "/api/v1/dashboards/{dashboard_id}/widgets/{widget_id}/data" in paths
    assert "/api/v1/datasets/{dataset_id}/exports/preview" in paths
    assert "/api/v1/datasets/{dataset_id}/exports" in paths
    assert "/api/v1/dashboards/{dashboard_id}/exports" in paths
    assert "/api/v1/exports/{export_id}" in paths
    assert "/api/v1/exports/{export_id}/download" in paths
    assert "/api/v1/exports/{export_id}/cancel" in paths
    assert "/api/v1/projects/{project_id}/exports" in paths
    assert "/api/v1/projects/{project_id}/exports/cleanup-expired" in paths
    assert "/api/v1/projects/{project_id}/report-audit-events" in paths
    assert "/api/v1/dashboards/{dashboard_id}/shares" in paths
    assert "/api/v1/dashboards/{dashboard_id}/shares/{share_id}/revoke" in paths
    assert "/api/v1/shared/dashboards/{token}" in paths
    assert "/api/v1/shared/dashboards/{token}/export" in paths
    # Verify Phase 11 authentication endpoints are registered
    assert "/api/v1/auth/login" in paths
    assert "/api/v1/auth/register" in paths
    assert "/api/v1/auth/refresh" in paths
    assert "/api/v1/auth/logout" in paths
    assert "/api/v1/auth/me" in paths
    assert "/api/v1/auth/invitations" in paths
    assert "/api/v1/auth/password-reset/request" in paths
    assert "/api/v1/health/diagnostics" in paths
