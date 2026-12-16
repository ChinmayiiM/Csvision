"""Health, readiness, operational diagnostics, and system metadata service."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path

from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.logging import scrub_sensitive_text
from app.core.runtime_status import RuntimeStatusRegistry, get_default_runtime_status
from app.db.session import check_database_connection
from app.models.notification import Notification
from app.repositories.export_repository import ExportRepository
from app.schemas.system import (
    ApiHealthResponse,
    ApplicationHealth,
    ComponentHealth,
    DependencyHealth,
    HealthResponse,
    OperationalDiagnosticsResponse,
    OperationalState,
    PhaseDescriptor,
    ReadinessResponse,
    SystemInfoResponse,
)
from app.storage.base import StorageBackend

logger = logging.getLogger(__name__)

_REQUIRED_CORE_TABLES = (
    "workspaces",
    "users",
    "workspace_memberships",
    "projects",
    "project_memberships",
    "datasets",
    "dataset_versions",
    "dashboards",
    "dashboard_revisions",
    "export_jobs",
    "tasks",
    "task_comments",
    "task_activity_events",
    "notifications",
    "auth_sessions",
    "auth_one_time_tokens",
)


@lru_cache(maxsize=1)
def get_expected_alembic_head() -> str | None:
    """Resolve the single Alembic migration head from repository script files."""
    try:
        backend_root = Path(__file__).resolve().parents[2]
        alembic_ini = backend_root / "alembic.ini"
        alembic_dir = backend_root / "alembic"
        if not alembic_dir.is_dir():
            return None
        cfg = AlembicConfig(str(alembic_ini)) if alembic_ini.is_file() else AlembicConfig()
        cfg.set_main_option("script_location", str(alembic_dir))
        script_dir = ScriptDirectory.from_config(cfg)
        return script_dir.get_current_head()
    except Exception:
        logger.warning("Unable to inspect Alembic script directory for expected head.")
        return None


def _probe_temp_dir_writable(temp_dir: Path) -> bool:
    """Verify export/CSV temp directory accepts read/write without exposing its path."""
    probe_file = temp_dir / f".diag_probe_{uuid.uuid4().hex}"
    try:
        temp_dir.mkdir(parents=True, exist_ok=True)
        probe_file.write_bytes(b"ok")
        return probe_file.read_bytes() == b"ok"
    except OSError:
        return False
    finally:
        try:
            probe_file.unlink(missing_ok=True)
        except OSError:
            pass


def _probe_database(db: Session) -> DependencyHealth:
    """Probe database connectivity without exposing credentials."""
    try:
        db_latency_ms = check_database_connection(db)
        return DependencyHealth(
            status="healthy",
            latency_ms=db_latency_ms,
            detail="Database connection verified.",
        )
    except (SQLAlchemyError, Exception) as exc:
        logger.error(
            "Database readiness check failed: %s",
            scrub_sensitive_text(str(exc)),
            extra={"exception_class": type(exc).__name__},
        )
        return DependencyHealth(
            status="unhealthy",
            detail="Database connection probe failed.",
        )


def _probe_storage(storage: StorageBackend) -> DependencyHealth:
    """Probe storage backend health without revealing internal filesystem paths."""
    try:
        storage_status = storage.healthcheck()
        safe_detail = (
            "Storage backend is writable and readable."
            if storage_status.healthy
            else (
                storage_status.detail
                if storage_status.detail
                and "/" not in storage_status.detail
                and "\\" not in storage_status.detail
                else "Storage read/write probe failed."
            )
        )
        return DependencyHealth(
            status="healthy" if storage_status.healthy else "unhealthy",
            detail=safe_detail,
            metadata={"backend": storage_status.backend},
        )
    except Exception as exc:
        logger.error(
            "Storage readiness check failed: %s",
            scrub_sensitive_text(str(exc)),
            extra={"exception_class": type(exc).__name__},
        )
        return DependencyHealth(
            status="unhealthy",
            detail="Storage health probe failed.",
        )


def _inspect_schema_and_migrations(
    db: Session, *, db_healthy: bool
) -> tuple[ComponentHealth, ComponentHealth]:
    """Read-only inspection of critical tables and Alembic migration revision."""
    expected_head = get_expected_alembic_head()
    if not db_healthy:
        unavailable_msg = "Skipped because database connection is unavailable."
        return (
            ComponentHealth(
                status="unavailable",
                detail=unavailable_msg,
                remediation="Restore PostgreSQL connectivity and retry diagnostics.",
                metadata={"expected_head": expected_head, "tracked": False},
            ),
            ComponentHealth(
                status="unavailable",
                detail=unavailable_msg,
                remediation="Restore PostgreSQL connectivity and retry diagnostics.",
                metadata={"required_tables": len(_REQUIRED_CORE_TABLES), "present_tables": 0},
            ),
        )

    try:
        conn = db.connection()
        inspector = inspect(conn)
        table_names = set(inspector.get_table_names())
    except Exception as exc:
        logger.error(
            "Database schema inspection failed",
            extra={"exception_class": type(exc).__name__},
        )
        return (
            ComponentHealth(
                status="unavailable",
                detail="Unable to inspect migration tracking table.",
                remediation="Check database permissions and connectivity.",
                metadata={"expected_head": expected_head, "tracked": False},
            ),
            ComponentHealth(
                status="unavailable",
                detail="Unable to inspect database schema.",
                remediation="Check database permissions and connectivity.",
                metadata={"required_tables": len(_REQUIRED_CORE_TABLES), "present_tables": 0},
            ),
        )

    missing_tables = [t for t in _REQUIRED_CORE_TABLES if t not in table_names]
    if missing_tables:
        schema_health = ComponentHealth(
            status="unavailable",
            detail=f"Missing {len(missing_tables)} required database table(s).",
            remediation="Apply pending Alembic migrations using 'alembic upgrade head'.",
            metadata={
                "required_tables": len(_REQUIRED_CORE_TABLES),
                "present_tables": len(_REQUIRED_CORE_TABLES) - len(missing_tables),
                "missing_tables": missing_tables,
            },
        )
    else:
        schema_health = ComponentHealth(
            status="healthy",
            detail="All required platform, task, export, and notification tables are present.",
            metadata={
                "required_tables": len(_REQUIRED_CORE_TABLES),
                "present_tables": len(_REQUIRED_CORE_TABLES),
                "missing_tables": [],
            },
        )

    if "alembic_version" not in table_names:
        migrations_health = ComponentHealth(
            status="degraded",
            detail="Alembic version table is not present; schema was not tracked via Alembic.",
            remediation="Run 'alembic upgrade head' against an Alembic-managed database.",
            metadata={
                "current_revision": None,
                "expected_head": expected_head,
                "tracked": False,
                "at_head": False,
            },
        )
    else:
        try:
            rows = list(db.execute(text("SELECT version_num FROM alembic_version")).scalars().all())
        except Exception as exc:
            logger.error(
                "Failed querying alembic_version",
                extra={"exception_class": type(exc).__name__},
            )
            migrations_health = ComponentHealth(
                status="degraded",
                detail="Unable to read alembic_version table.",
                remediation="Verify alembic_version readability and migration state.",
                metadata={"expected_head": expected_head, "tracked": True, "at_head": False},
            )
        else:
            current_rev = rows[0] if len(rows) == 1 else (",".join(rows) if rows else None)
            if expected_head and current_rev == expected_head:
                migrations_health = ComponentHealth(
                    status="healthy",
                    detail="Database migration revision matches application head.",
                    metadata={
                        "current_revision": current_rev,
                        "expected_head": expected_head,
                        "tracked": True,
                        "at_head": True,
                    },
                )
            else:
                migrations_health = ComponentHealth(
                    status="degraded",
                    detail="Database migration revision does not match application head.",
                    remediation="Inspect 'alembic current' and apply 'alembic upgrade head'.",
                    metadata={
                        "current_revision": current_rev,
                        "expected_head": expected_head,
                        "tracked": True,
                        "at_head": False,
                    },
                )

    return migrations_health, schema_health


def _inspect_exports(
    settings: Settings,
    db: Session,
    *,
    db_healthy: bool,
    schema_ready: bool,
    runtime_status: RuntimeStatusRegistry,
) -> ComponentHealth:
    """Inspect export processing queue counts, runtime telemetry, and temp writability."""
    temp_ok = _probe_temp_dir_writable(settings.CSV_TEMP_DIR)
    rt = runtime_status.get_export_snapshot()
    meta: dict[str, object] = {
        "execution_mode": "synchronous+background_local",
        "temp_dir_writable": temp_ok,
        "stale_threshold_minutes": settings.EXPORT_STALE_JOB_MINUTES,
        "active_in_process": rt["active_jobs"],
        "completed_in_process": rt["completed_jobs"],
        "failed_in_process": rt["failed_jobs"],
        "skipped_duplicate_claims": rt["skipped_duplicate_claims"],
        "recovered_stale_jobs": rt["recovered_stale_jobs"],
        "last_failure_at": rt["last_failure_at"],
        "last_error_code": rt["last_error_code"],
    }

    if not db_healthy or not schema_ready:
        return ComponentHealth(
            status="unavailable",
            detail="Export subsystem unavailable because database or schema is not ready.",
            remediation="Restore database connectivity and apply migrations.",
            metadata=meta,
        )

    stale_cutoff = datetime.now(UTC) - timedelta(minutes=settings.EXPORT_STALE_JOB_MINUTES)
    try:
        counts = ExportRepository.get_job_status_counts(db, stale_cutoff=stale_cutoff)
        meta["job_counts"] = counts
    except Exception as exc:
        logger.error(
            "Export job status probe failed",
            extra={"exception_class": type(exc).__name__},
        )
        return ComponentHealth(
            status="degraded",
            detail="Unable to query export job queue metrics.",
            remediation="Check database permissions on export_jobs table.",
            metadata=meta,
        )

    stale_count = counts.get("stale", 0)
    if not temp_ok:
        return ComponentHealth(
            status="degraded",
            detail="Temporary export rendering directory is not writable.",
            remediation="Verify write permissions and free disk space for CSV_TEMP_DIR.",
            metadata=meta,
        )
    if stale_count > 0:
        return ComponentHealth(
            status="degraded",
            detail=f"Detected {stale_count} stale pending/processing export job(s).",
            remediation="Restart the API server or review stale export jobs before retrying.",
            metadata=meta,
        )
    return ComponentHealth(
        status="healthy",
        detail="Export processing engine is operational.",
        metadata=meta,
    )


def _inspect_reminder_worker(
    settings: Settings,
    runtime_status: RuntimeStatusRegistry,
) -> ComponentHealth:
    """Report real in-process task reminder worker status or standby external-worker mode."""
    snap = runtime_status.get_reminder_snapshot()
    if not settings.TASK_REMINDER_ENABLED:
        return ComponentHealth(
            status="healthy",
            detail="In-process reminder thread is disabled (run standalone CLI/cron worker).",
            remediation=(
                "Run 'python -m app.workers.task_reminders --once' on a schedule, "
                "or set TASK_REMINDER_ENABLED=true for single-process deployments."
            ),
            metadata=snap,
        )

    if snap["shutting_down"]:
        return ComponentHealth(
            status="degraded",
            detail="Task reminder worker is shutting down gracefully.",
            metadata=snap,
        )

    if not snap["thread_alive"]:
        return ComponentHealth(
            status="unavailable",
            detail="Task reminder worker is enabled but its thread is not running.",
            remediation="Inspect backend logs for startup/thread errors and restart the service.",
            metadata=snap,
        )

    if snap["consecutive_failures"] > 0:
        return ComponentHealth(
            status="degraded",
            detail=(
                f"Reminder worker has {snap['consecutive_failures']} consecutive failed cycle(s)."
            ),
            remediation="Check structured worker logs for exception_class and database health.",
            metadata=snap,
        )

    # Check heartbeat staleness when at least one run has happened or after grace window.
    stale_limit = max(settings.TASK_REMINDER_INTERVAL_SECONDS * 3, 60)
    reference_iso = snap["last_run_at"] or snap["started_at"]
    if reference_iso:
        ref_dt = datetime.fromisoformat(reference_iso)
        age_seconds = (datetime.now(UTC) - ref_dt).total_seconds()
        if age_seconds > stale_limit and not snap["running_cycle"]:
            return ComponentHealth(
                status="degraded",
                detail="Task reminder worker heartbeat is overdue.",
                remediation="Inspect worker thread logs or switch to the standalone CLI worker.",
                metadata={**snap, "heartbeat_age_seconds": round(age_seconds, 1)},
            )

    return ComponentHealth(
        status="healthy",
        detail="In-process task reminder worker is running normally.",
        metadata=snap,
    )


def _inspect_notifications(
    settings: Settings,
    db: Session,
    *,
    db_healthy: bool,
    schema_ready: bool,
) -> ComponentHealth:
    """Verify notification persistence readiness without exposing recipient data."""
    meta = {
        "in_app_enabled": True,
        "in_process_reminders_enabled": settings.TASK_REMINDER_ENABLED,
        "reminder_windows_hours": settings.TASK_REMINDER_UPCOMING_WINDOWS_HOURS,
        "overdue_reminders_enabled": settings.TASK_REMINDER_OVERDUE_ENABLED,
    }
    if not db_healthy or not schema_ready:
        return ComponentHealth(
            status="unavailable",
            detail="Notification subsystem unavailable because database or schema is not ready.",
            remediation="Restore database connectivity and run 'alembic upgrade head'.",
            metadata=meta,
        )
    try:
        db.execute(select(Notification.id).limit(1)).first()
        return ComponentHealth(
            status="healthy",
            detail="Notification inbox storage is accessible.",
            metadata=meta,
        )
    except Exception as exc:
        logger.error(
            "Notification subsystem probe failed",
            extra={"exception_class": type(exc).__name__},
        )
        return ComponentHealth(
            status="degraded",
            detail="Notification table probe failed.",
            remediation="Verify migration 0011_notifications and database permissions.",
            metadata=meta,
        )


def _combine_states(states: list[OperationalState]) -> OperationalState:
    if any(s == "unavailable" for s in states):
        return "unavailable"
    if any(s == "degraded" for s in states):
        return "degraded"
    return "healthy"


def _to_dependency_status(state: OperationalState) -> str:
    if state == "healthy":
        return "healthy"
    if state == "degraded":
        return "degraded"
    return "unhealthy"


def get_liveness_status(settings: Settings) -> HealthResponse:
    """Return service liveness metadata without hitting external dependencies."""
    return HealthResponse(
        status="ok",
        service=settings.APP_NAME,
        version=settings.APP_VERSION,
        environment=settings.APP_ENV,
        timestamp=datetime.now(UTC),
    )


def get_operational_diagnostics(
    settings: Settings,
    db: Session,
    storage: StorageBackend,
    *,
    runtime_status: RuntimeStatusRegistry | None = None,
) -> OperationalDiagnosticsResponse:
    """Compute all 9 non-sensitive subsystem diagnostic checks."""
    rt = runtime_status or get_default_runtime_status()
    db_probe = _probe_database(db)
    db_healthy = db_probe.status == "healthy"
    storage_probe = _probe_storage(storage)
    storage_healthy = storage_probe.status == "healthy"

    migrations_health, schema_health = _inspect_schema_and_migrations(db, db_healthy=db_healthy)
    schema_ready = schema_health.status == "healthy"
    exports_health = _inspect_exports(
        settings, db, db_healthy=db_healthy, schema_ready=schema_ready, runtime_status=rt
    )
    reminder_health = _inspect_reminder_worker(settings, rt)
    notifications_health = _inspect_notifications(
        settings, db, db_healthy=db_healthy, schema_ready=schema_ready
    )
    jwt_configured = len((settings.AUTH_JWT_SECRET_KEY or "").strip()) >= 32
    auth_health = ComponentHealth(
        status=(
            "healthy"
            if jwt_configured and schema_ready
            else ("unavailable" if not schema_ready else "degraded")
        ),
        detail=(
            "Authentication subsystem configured and session storage ready."
            if jwt_configured and schema_ready
            else (
                "Authentication signing key is missing or too short."
                if not jwt_configured
                else "Authentication session tables are unavailable."
            )
        ),
        remediation=(
            None
            if jwt_configured and schema_ready
            else (
                "Set AUTH_JWT_SECRET_KEY to a random secret of at least 32 characters."
                if not jwt_configured
                else "Run 'alembic upgrade head' to apply migration 0012_auth_and_sessions."
            )
        ),
        metadata={
            "signing_key_configured": jwt_configured,
            "self_registration_enabled": settings.AUTH_SELF_REGISTRATION_ENABLED,
            "email_provider_configured": settings.AUTH_EMAIL_PROVIDER != "none",
        },
    )

    api_health = ComponentHealth(
        status="degraded" if rt.shutting_down else "healthy",
        detail="API server is shutting down." if rt.shutting_down else "API process is responsive.",
        metadata={
            "uptime_seconds": rt.uptime_seconds(),
            "shutting_down": rt.shutting_down,
        },
    )

    database_component = ComponentHealth(
        status="healthy" if db_healthy else "unavailable",
        latency_ms=db_probe.latency_ms,
        detail=db_probe.detail,
        remediation=(
            None
            if db_healthy
            else "Verify PostgreSQL service status, network reachability, and DATABASE_URL."
        ),
    )

    storage_component = ComponentHealth(
        status="healthy" if storage_healthy else "unavailable",
        detail=storage_probe.detail,
        remediation=(
            None
            if storage_healthy
            else "Verify storage directory permissions, mount availability, and disk capacity."
        ),
        metadata=storage_probe.metadata,
    )

    workers_state = _combine_states([exports_health.status, reminder_health.status])
    background_workers_component = ComponentHealth(
        status=workers_state,
        detail=(
            "Export processing and reminder scheduler are healthy."
            if workers_state == "healthy"
            else "One or more background worker subsystems need attention."
        ),
        remediation=(
            None
            if workers_state == "healthy"
            else "Inspect exports and task_reminder_worker diagnostics for recovery steps."
        ),
        metadata={
            "exports_status": exports_health.status,
            "task_reminder_status": reminder_health.status,
        },
    )

    components = {
        "api": api_health,
        "auth": auth_health,
        "database": database_component,
        "migrations": migrations_health,
        "schema": schema_health,
        "storage": storage_component,
        "background_workers": background_workers_component,
        "exports": exports_health,
        "task_reminder_worker": reminder_health,
        "notifications": notifications_health,
    }

    if not db_healthy or not schema_ready or not storage_healthy:
        overall: OperationalState = "unavailable"
    else:
        overall = _combine_states([c.status for c in components.values()])

    return OperationalDiagnosticsResponse(
        status=overall,
        service=settings.APP_NAME,
        version=settings.APP_VERSION,
        environment=settings.APP_ENV,
        timestamp=datetime.now(UTC),
        uptime_seconds=rt.uptime_seconds(),
        components=components,
    )


def get_readiness_status(
    settings: Settings,
    db: Session,
    storage: StorageBackend,
    *,
    runtime_status: RuntimeStatusRegistry | None = None,
) -> tuple[ReadinessResponse, bool]:
    """Check database, storage, schema, migrations, and subsystems; return (response, is_ready)."""
    diag = get_operational_diagnostics(settings, db, storage, runtime_status=runtime_status)
    db_comp = diag.components["database"]
    storage_comp = diag.components["storage"]
    mig_comp = diag.components["migrations"]
    schema_comp = diag.components["schema"]
    exports_comp = diag.components["exports"]
    reminder_comp = diag.components["task_reminder_worker"]
    notif_comp = diag.components["notifications"]

    migrations_tracked = bool((mig_comp.metadata or {}).get("tracked"))
    migration_blocking = migrations_tracked and mig_comp.status != "healthy"

    is_ready = (
        db_comp.status == "healthy"
        and storage_comp.status == "healthy"
        and schema_comp.status == "healthy"
        and not migration_blocking
    )

    checks = {
        "database": DependencyHealth(
            status=_to_dependency_status(db_comp.status),
            latency_ms=db_comp.latency_ms,
            detail=db_comp.detail,
        ),
        "storage": DependencyHealth(
            status=_to_dependency_status(storage_comp.status),
            detail=storage_comp.detail,
            metadata=storage_comp.metadata,
        ),
        "migrations": DependencyHealth(
            status=_to_dependency_status(mig_comp.status),
            detail=mig_comp.detail,
            metadata=mig_comp.metadata,
        ),
        "schema": DependencyHealth(
            status=_to_dependency_status(schema_comp.status),
            detail=schema_comp.detail,
            metadata=schema_comp.metadata,
        ),
        "exports": DependencyHealth(
            status=_to_dependency_status(exports_comp.status),
            detail=exports_comp.detail,
            metadata=exports_comp.metadata,
        ),
        "task_reminder_worker": DependencyHealth(
            status=_to_dependency_status(reminder_comp.status),
            detail=reminder_comp.detail,
            metadata=reminder_comp.metadata,
        ),
        "notifications": DependencyHealth(
            status=_to_dependency_status(notif_comp.status),
            detail=notif_comp.detail,
            metadata=notif_comp.metadata,
        ),
    }

    response = ReadinessResponse(
        status="ready" if is_ready else "degraded",
        service=settings.APP_NAME,
        version=settings.APP_VERSION,
        environment=settings.APP_ENV,
        timestamp=diag.timestamp,
        checks=checks,
    )
    return response, is_ready


def get_api_health_status(
    settings: Settings,
    db: Session,
    storage: StorageBackend,
    *,
    runtime_status: RuntimeStatusRegistry | None = None,
) -> ApiHealthResponse:
    """Return /api/v1/health payload preserving legacy keys plus full diagnostics."""
    diag = get_operational_diagnostics(settings, db, storage, runtime_status=runtime_status)
    db_comp = diag.components["database"]
    storage_comp = diag.components["storage"]
    core_healthy = db_comp.status == "healthy" and storage_comp.status == "healthy"
    return ApiHealthResponse(
        status="ok" if core_healthy else "degraded",
        timestamp=diag.timestamp,
        application=ApplicationHealth(
            status="healthy",
            service=settings.APP_NAME,
            version=settings.APP_VERSION,
            environment=settings.APP_ENV,
        ),
        database=DependencyHealth(
            status="healthy" if db_comp.status == "healthy" else "unhealthy",
            latency_ms=db_comp.latency_ms,
            detail=db_comp.detail,
        ),
        storage=DependencyHealth(
            status="healthy" if storage_comp.status == "healthy" else "unhealthy",
            detail=storage_comp.detail,
            metadata=storage_comp.metadata,
        ),
        diagnostics=diag,
    )


def get_system_info(settings: Settings) -> SystemInfoResponse:
    """Return non-sensitive architectural and phase status information."""
    return SystemInfoResponse(
        service=settings.APP_NAME,
        version=settings.APP_VERSION,
        environment=settings.APP_ENV,
        api_prefix=settings.API_V1_PREFIX,
        storage_backend=settings.STORAGE_BACKEND,
        active_phase=10,
        hierarchy=[
            "Platform",
            "Company / Workspace",
            "Users & Projects",
            "Project Members (ADMIN | EDITOR | VIEWER)",
            "Datasets & Dataset Versions",
            "Data Quality Reports",
            "Dashboards & Charts",
            "Exports",
        ],
        capabilities=[
            "health_liveness_and_readiness",
            "centralized_operational_diagnostics",
            "structured_logging_and_request_correlation",
            "centralized_error_handling",
            "alembic_database_migrations",
            "streaming_storage_abstraction",
            "multi_tenant_workspaces_and_memberships",
            "workspace_scoped_projects_and_rbac",
            "centralized_permission_policy_engine",
            "universal_csv_format_detection_and_type_inference",
            "streaming_csv_ingestion_and_parquet_conversion",
            "duckdb_dataset_profiling_and_quality_validation",
            "non_destructive_cleaning_preview_and_apply",
            "universal_automatic_analytics_and_intelligence",
            "validated_filter_and_grouped_aggregation_engine",
            "automatic_dashboard_generation_and_recommendations",
            "dashboard_revisions_publication_and_widget_data",
            "advanced_dashboard_and_widget_customization",
            "responsive_breakpoint_layouts_and_theme_presets",
            "schema_aware_dashboard_builder_metadata",
            "multi_dataset_filter_mappings_and_widget_interactions",
            "explicit_dataset_version_promotion_and_rollback",
            "version_comparison_lineage_and_dependency_awareness",
            "dataset_archival_restoration_and_lifecycle_audit",
            "csv_xlsx_and_paginated_pdf_exports",
            "analytical_report_and_dashboard_snapshot_exports",
            "revocable_revision_pinned_dashboard_sharing",
            "export_job_tracking_retention_and_audit_logs",
            "request_body_limits_log_redaction_and_cache_isolation",
            "bounded_rate_limiting_and_hardened_lifecycle_guards",
            "team_and_task_management_workflows",
            "in_app_notifications_and_deadline_reminders",
            "worker_recovery_and_idempotent_job_claiming",
        ],
        roadmap=[
            PhaseDescriptor(
                phase=1, name="Project Foundation and Architecture", status="completed"
            ),
            PhaseDescriptor(
                phase=2,
                name="Workspace, Project and Membership Management Backend",
                status="completed",
            ),
            PhaseDescriptor(
                phase=3, name="Universal CSV Upload and Processing Engine", status="completed"
            ),
            PhaseDescriptor(
                phase=4, name="Data Profiling, Validation and Cleaning", status="completed"
            ),
            PhaseDescriptor(
                phase=5, name="Automatic Analytics and Intelligence Engine", status="completed"
            ),
            PhaseDescriptor(phase=6, name="Automatic Dashboard Generation", status="completed"),
            PhaseDescriptor(
                phase=7,
                name="Advanced Dashboard Configuration and Customization",
                status="completed",
            ),
            PhaseDescriptor(
                phase=8,
                name="Advanced Dataset Management and Versioning",
                status="completed",
            ),
            PhaseDescriptor(phase=9, name="Reports, Export and Sharing", status="completed"),
            PhaseDescriptor(
                phase=10,
                name="Backend Integration, Security, Reliability and Performance Hardening",
                status="completed",
            ),
            PhaseDescriptor(
                phase=11,
                name="Authentication and Multi-Tenant Security Integration",
                status="planned",
            ),
            PhaseDescriptor(
                phase=12, name="Security, Performance and Production Readiness", status="planned"
            ),
        ],
    )
