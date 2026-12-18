"""Phase 10 operational diagnostics, logging, worker reliability, and recovery tests."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from app.api.deps import get_db, get_storage
from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.logging import ConsoleLogFormatter, JsonLogFormatter, scrub_sensitive_text
from app.core.runtime_status import RuntimeStatusRegistry
from app.db.base import Base
from app.db.session import create_db_engine, get_session_factory
from app.main import create_app
from app.models.enums import (
    ExportFormat,
    ExportJobStatus,
    ExportSourceType,
    MembershipStatus,
    ProjectRole,
    TaskPriority,
    TaskStatus,
    TaskType,
    UserStatus,
    WorkspaceRole,
    WorkspaceStatus,
)
from app.models.export_job import ExportJob
from app.models.project import Project
from app.models.project_membership import ProjectMembership
from app.models.task import Task
from app.models.user import User
from app.models.workspace import Workspace
from app.models.workspace_membership import WorkspaceMembership
from app.repositories.export_repository import ExportRepository
from app.services.export_service import ExportService, execute_export_job_background
from app.services.health_service import get_expected_alembic_head
from app.services.permission_service import ActorIdentity
from app.services.task_reminder_service import TaskReminderService
from app.storage.base import StorageHealthStatus
from app.storage.local import LocalFilesystemStorage
from app.workers import task_reminders
from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import text
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session


def _seed_export_actor_and_project(db: Session) -> tuple[ActorIdentity, Workspace, Project]:
    user = User(
        id=uuid.uuid4(),
        email=f"ops.{uuid.uuid4().hex[:6]}@example.com",
        full_name="Ops Tester",
        status=UserStatus.ACTIVE,
    )
    ws = Workspace(
        id=uuid.uuid4(),
        name="Ops Workspace",
        slug=f"ops-ws-{uuid.uuid4().hex[:6]}",
        status=WorkspaceStatus.ACTIVE,
    )
    db.add_all([user, ws])
    db.flush()
    wm = WorkspaceMembership(
        id=uuid.uuid4(),
        workspace_id=ws.id,
        user_id=user.id,
        workspace_role=WorkspaceRole.OWNER,
        status=MembershipStatus.ACTIVE,
    )
    proj = Project(
        id=uuid.uuid4(),
        workspace_id=ws.id,
        name="Ops Project",
        slug=f"ops-proj-{uuid.uuid4().hex[:6]}",
        created_by=user.id,
    )
    db.add_all([wm, proj])
    db.flush()
    db.add(
        ProjectMembership(
            id=uuid.uuid4(),
            workspace_id=ws.id,
            project_id=proj.id,
            user_id=user.id,
            role=ProjectRole.ADMIN,
            status=MembershipStatus.ACTIVE,
        )
    )
    db.commit()
    actor = ActorIdentity(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        status=UserStatus.ACTIVE,
        auth_mode="test",
    )
    return actor, ws, proj


def _make_export_job(
    ws_id: uuid.UUID,
    proj_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    status: ExportJobStatus = ExportJobStatus.PENDING,
    created_at: datetime | None = None,
    started_at: datetime | None = None,
    idempotency_key: str | None = None,
) -> ExportJob:
    now = datetime.now(UTC)
    return ExportJob(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        project_id=proj_id,
        requested_by=user_id,
        export_type=ExportSourceType.DATASET_ROWS,
        export_format=ExportFormat.CSV,
        config_hash="a" * 64,
        idempotency_key=idempotency_key,
        execution_mode="background_local",
        status=status,
        output_filename="report.csv",
        content_type="text/csv",
        created_at=created_at or now,
        updated_at=created_at or now,
        started_at=started_at,
    )


def test_diagnostics_endpoint_and_security_redaction(
    client: TestClient, test_settings: Settings
) -> None:
    res = client.get("/api/v1/health/diagnostics")
    assert res.status_code == 200
    body = res.json()
    raw_text = json.dumps(body)

    for key in (
        "api",
        "auth",
        "database",
        "migrations",
        "schema",
        "storage",
        "background_workers",
        "exports",
        "task_reminder_worker",
        "notifications",
    ):
        assert key in body["components"]

    assert body["components"]["api"]["status"] == "healthy"
    assert body["components"]["database"]["status"] == "healthy"
    assert body["components"]["schema"]["status"] == "healthy"
    assert body["components"]["storage"]["status"] == "healthy"
    assert body["components"]["notifications"]["status"] == "healthy"
    assert body["components"]["exports"]["status"] == "healthy"
    # Disabled by default => honest standby external mode
    assert body["components"]["task_reminder_worker"]["status"] == "healthy"
    assert body["components"]["task_reminder_worker"]["metadata"]["mode"] == "external_or_disabled"
    # create_all fixture does not create alembic_version => transparently degraded (untracked)
    assert body["components"]["migrations"]["status"] == "degraded"
    assert body["components"]["migrations"]["metadata"]["tracked"] is False

    # Never expose internal paths, emails, or DSNs
    assert test_settings.DEV_IDENTITY_EMAIL not in raw_text
    assert str(test_settings.LOCAL_STORAGE_PATH) not in raw_text
    assert str(test_settings.CSV_TEMP_DIR) not in raw_text
    assert "sqlite:///" not in raw_text
    assert "postgresql" not in raw_text.lower()


def test_diagnostics_reports_database_unavailable_and_sanitizes_storage_errors(
    test_settings: Settings, tmp_path: Path
) -> None:
    class _FailingSession:
        def execute(self, *_args, **_kwargs) -> None:
            raise OperationalError("SELECT 1", {}, RuntimeError("pw=supersecret@db-internal"))

        def connection(self):
            raise OperationalError("SELECT 1", {}, RuntimeError("pw=supersecret@db-internal"))

        def close(self) -> None:
            return None

    class _LeakyStorage(LocalFilesystemStorage):
        def healthcheck(self) -> StorageHealthStatus:
            return StorageHealthStatus(
                healthy=False,
                backend="local",
                root_location=str(tmp_path),
                detail=f"Permission denied: {tmp_path}/secret",
            )

    app = create_app(settings_override=test_settings)
    app.dependency_overrides[get_db] = lambda: _FailingSession()
    app.dependency_overrides[get_storage] = lambda: _LeakyStorage(tmp_path)

    with TestClient(app) as c:
        res = c.get("/api/v1/health/diagnostics")
    assert res.status_code == 200
    body = res.json()
    raw = json.dumps(body)
    assert body["status"] == "unavailable"
    assert body["components"]["database"]["status"] == "unavailable"
    assert body["components"]["migrations"]["status"] == "unavailable"
    assert body["components"]["schema"]["status"] == "unavailable"
    assert body["components"]["exports"]["status"] == "unavailable"
    assert body["components"]["notifications"]["status"] == "unavailable"
    assert body["components"]["storage"]["status"] == "unavailable"
    assert "supersecret" not in raw
    assert str(tmp_path) not in raw


def test_diagnostics_migration_tracking_healthy_and_outdated_returns_503(
    test_settings: Settings,
) -> None:
    head = get_expected_alembic_head()
    assert head is not None

    app = create_app(settings_override=test_settings)
    Base.metadata.create_all(bind=app.state.engine)
    with app.state.engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
        conn.execute(text("INSERT INTO alembic_version (version_num) VALUES (:v)"), {"v": head})

    with TestClient(app) as c:
        diag = c.get("/api/v1/health/diagnostics").json()
        assert diag["components"]["migrations"]["status"] == "healthy"
        assert diag["components"]["migrations"]["metadata"]["at_head"] is True
        assert c.get("/health/ready").status_code == 200

        with app.state.engine.begin() as conn:
            conn.exec_driver_sql("UPDATE alembic_version SET version_num = '0009_old_rev'")

        diag_stale = c.get("/api/v1/health/diagnostics").json()
        assert diag_stale["components"]["migrations"]["status"] == "degraded"
        assert diag_stale["components"]["migrations"]["metadata"]["at_head"] is False
        ready_res = c.get("/health/ready")
        assert ready_res.status_code == 503
        assert ready_res.json()["checks"]["migrations"]["status"] == "degraded"

    app.state.engine.dispose()


def test_diagnostics_worker_states_and_graceful_shutdown(test_settings: Settings) -> None:
    # 1. Enabled worker with stopped thread => unavailable
    enabled_settings = test_settings.model_copy(
        update={"TASK_REMINDER_ENABLED": True, "TASK_REMINDER_INTERVAL_SECONDS": 60}
    )
    app = create_app(settings_override=enabled_settings)
    Base.metadata.create_all(bind=app.state.engine)

    with TestClient(app) as c:
        # While inside context, lifespan started reminder thread => healthy
        live_diag = c.get("/api/v1/health/diagnostics").json()
        assert live_diag["components"]["task_reminder_worker"]["status"] == "healthy"
        assert live_diag["components"]["task_reminder_worker"]["metadata"]["thread_alive"] is True

        # Simulate failure cycle => degraded
        app.state.runtime_status.record_reminder_cycle_failure("OperationalError")
        deg_diag = c.get("/api/v1/health/diagnostics").json()
        assert deg_diag["components"]["task_reminder_worker"]["status"] == "degraded"
        assert deg_diag["components"]["background_workers"]["status"] == "degraded"

        # Simulate stale heartbeat after clearing failures => degraded
        app.state.runtime_status.record_reminder_cycle_success({"scanned": 0})
        with app.state.runtime_status._lock:
            app.state.runtime_status._reminder.last_run_at = datetime.now(UTC) - timedelta(
                seconds=600
            )
        stale_diag = c.get("/api/v1/health/diagnostics").json()
        assert stale_diag["components"]["task_reminder_worker"]["status"] == "degraded"

        # Simulate dead worker thread => unavailable
        app.state.runtime_status.record_reminder_thread_stopped()
        dead_diag = c.get("/api/v1/health/diagnostics").json()
        assert dead_diag["components"]["task_reminder_worker"]["status"] == "unavailable"

    # After context exit, shutdown marked cleanly and engine disposed
    assert app.state.runtime_status.shutting_down is True
    assert app.state.runtime_status.get_reminder_snapshot()["thread_alive"] is False


def test_database_exception_handlers_return_controlled_responses(
    test_settings: Settings,
) -> None:
    app = create_app(settings_override=test_settings)
    router = APIRouter()

    @router.get("/_ops/op-err")
    def _op_err():
        raise OperationalError(
            "SELECT password FROM secret",
            {},
            RuntimeError("postgresql://admin:hidden@host/db"),
        )

    @router.get("/_ops/sa-err")
    def _sa_err():
        raise SQLAlchemyError("internal SQL leak")

    app.include_router(router)
    with TestClient(app, raise_server_exceptions=False) as c:
        r1 = c.get("/_ops/op-err", headers={"X-Request-ID": "req-db-503"})
        assert r1.status_code == 503
        assert r1.json()["error"]["code"] == "DATABASE_UNAVAILABLE"
        assert r1.json()["error"]["request_id"] == "req-db-503"
        assert "hidden" not in r1.text
        assert "SELECT password" not in r1.text

        r2 = c.get("/_ops/sa-err")
        assert r2.status_code == 500
        assert r2.json()["error"]["code"] == "DATABASE_ERROR"
        assert "internal SQL leak" not in r2.text


def test_structured_logging_and_redaction(test_settings: Settings, capsys) -> None:
    raw = (
        "postgresql+psycopg2://usr:pw123@db/app "
        "Bearer abcdefgh12345678 password=topsecret api_key=key987 "
        "/shared/dashboards/tok_ABCDEFGHIJ123456"
    )
    scrubbed = scrub_sensitive_text(raw)
    assert "pw123" not in scrubbed
    assert "abcdefgh12345678" not in scrubbed
    assert "topsecret" not in scrubbed
    assert "key987" not in scrubbed
    assert "tok_ABCDEFGHIJ123456" not in scrubbed

    json_fmt = JsonLogFormatter()
    console_fmt = ConsoleLogFormatter()
    rec = logging.LogRecord(
        name="app.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Worker cycle done token=secret123",
        args=(),
        exc_info=None,
    )
    rec.request_id = "req-log-1"
    rec.export_job_id = "job-123"
    rec.email = "alice@example.com"
    rec.duration_ms = 12.5

    parsed = json.loads(json_fmt.format(rec))
    assert parsed["request_id"] == "req-log-1"
    assert parsed["context"]["export_job_id"] == "job-123"
    assert parsed["context"]["email"] == "[REDACTED]"
    assert "secret123" not in parsed["message"]

    console_line = console_fmt.format(rec)
    assert "export_job_id" in console_line
    assert "alice@example.com" not in console_line
    assert "secret123" not in console_line

    # Verify HTTP access log records route template, status, duration, and error_code
    info_settings = test_settings.model_copy(update={"LOG_LEVEL": "INFO", "LOG_FORMAT": "json"})
    app = create_app(settings_override=info_settings)
    with TestClient(app) as c:
        res = c.get("/api/v1/does-not-exist", headers={"X-Request-ID": "req-access-1"})
        assert res.status_code == 404
    captured = capsys.readouterr().out
    access_events = []
    for line in captured.splitlines():
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if payload.get("logger") == "app.access":
            access_events.append(payload)
    assert access_events
    ev = access_events[-1]
    assert ev["request_id"] == "req-access-1"
    assert ev["context"]["http_method"] == "GET"
    assert ev["context"]["status_code"] == 404
    assert isinstance(ev["context"]["duration_ms"], float)
    assert ev["context"]["error_code"] == "NOT_FOUND"
    assert ev["context"]["route"] == "/api/v1/does-not-exist"


def test_export_atomic_claim_failure_retry_and_startup_recovery(
    test_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage = LocalFilesystemStorage(test_settings.LOCAL_STORAGE_PATH)
    engine = create_db_engine(test_settings)
    Base.metadata.create_all(bind=engine)
    factory = get_session_factory(engine)
    rt = RuntimeStatusRegistry()

    try:
        with factory() as db:
            actor, ws, proj = _seed_export_actor_and_project(db)
            now = datetime.now(UTC)
            old_ts = now - timedelta(minutes=test_settings.EXPORT_STALE_JOB_MINUTES + 10)
            stale_proc = _make_export_job(
                ws.id,
                proj.id,
                actor.user_id,
                status=ExportJobStatus.PROCESSING,
                created_at=old_ts,
                started_at=old_ts,
            )
            stale_pend = _make_export_job(
                ws.id,
                proj.id,
                actor.user_id,
                status=ExportJobStatus.PENDING,
                created_at=old_ts,
            )
            fresh_pend = _make_export_job(
                ws.id,
                proj.id,
                actor.user_id,
                status=ExportJobStatus.PENDING,
                created_at=now,
                idempotency_key="retry-key-1",
            )
            db.add_all([stale_proc, stale_pend, fresh_pend])
            db.commit()
            stale_proc_id = stale_proc.id
            stale_pend_id = stale_pend.id
            fresh_pend_id = fresh_pend.id
            ws_id = ws.id
            proj_id = proj.id

            # 1. Startup recovery marks orphaned jobs FAILED without touching fresh PENDING
            recovered = ExportService.recover_stale_jobs(
                db, test_settings, now=now, runtime_status=rt
            )
            assert recovered == 2
            assert rt.get_export_snapshot()["recovered_stale_jobs"] == 2
            assert db.get(ExportJob, stale_proc_id).error_code == "EXPORT_WORKER_INTERRUPTED"
            assert db.get(ExportJob, stale_pend_id).error_code == "EXPORT_WORKER_INTERRUPTED"
            assert db.get(ExportJob, fresh_pend_id).status == ExportJobStatus.PENDING

            # 2. Atomic claim prevents duplicate execution
            assert ExportRepository.claim_pending_job(db, fresh_pend_id, started_at=now) is True
            assert ExportRepository.claim_pending_job(db, fresh_pend_id, started_at=now) is False
            db.rollback()

            # 3. Calling execute_export_job on already-PROCESSING job skips cleanly
            stale_proc_ref = db.get(ExportJob, stale_proc_id)
            ExportService.execute_export_job(
                db, actor, test_settings, storage, stale_proc_ref, runtime_status=rt
            )
            assert rt.get_export_snapshot()["skipped_duplicate_claims"] == 1

        # 4. Failed background export persists FAILED, rolls back cleanly, and allows retry
        def _boom(*_args, **_kwargs):
            raise RuntimeError("simulated renderer crash")

        monkeypatch.setattr(ExportService, "_render_job_to_file", _boom)
        execute_export_job_background(
            factory, storage, test_settings, fresh_pend_id, actor, runtime_status=rt
        )
        with factory() as db:
            failed = db.get(ExportJob, fresh_pend_id)
            assert failed is not None
            assert failed.status == ExportJobStatus.FAILED
            assert failed.error_code == "EXPORT_EXECUTION_FAILED"
            assert rt.get_export_snapshot()["failed_jobs"] == 1

            # Retry allowed under the same idempotency_key because prior job is FAILED
            retry_job = _make_export_job(
                ws_id,
                proj_id,
                actor.user_id,
                status=ExportJobStatus.PENDING,
                idempotency_key="retry-key-1",
            )
            db.add(retry_job)
            db.commit()

            def _fake_render(_db, _actor, _settings, _storage, _job, out_path: Path):
                out_path.write_bytes(b"col\n1\n")
                import hashlib

                data = b"col\n1\n"
                return 1, len(data), hashlib.sha256(data).hexdigest()

            monkeypatch.setattr(ExportService, "_render_job_to_file", _fake_render)
            ExportService.execute_export_job(
                db, actor, test_settings, storage, retry_job, runtime_status=rt
            )
            db.refresh(retry_job)
            assert retry_job.status == ExportJobStatus.COMPLETED
            assert rt.get_export_snapshot()["completed_jobs"] == 1
    finally:
        engine.dispose()


def test_reminder_worker_idempotency_overlap_lock_and_transient_retry(
    test_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_db_engine(test_settings)
    Base.metadata.create_all(bind=engine)
    factory = get_session_factory(engine)
    rt = RuntimeStatusRegistry()

    try:
        with factory() as db:
            actor, ws, _proj = _seed_export_actor_and_project(db)
            t = Task(
                id=uuid.uuid4(),
                workspace_id=ws.id,
                title="Reminder Reliability Check",
                task_type=TaskType.GENERAL,
                priority=TaskPriority.HIGH,
                status=TaskStatus.IN_PROGRESS,
                assignee_id=actor.user_id,
                created_by=actor.user_id,
                due_at=datetime.now(UTC) + timedelta(hours=2),
            )
            db.add(t)
            db.commit()

        # First cycle creates reminder; second identical cycle skips duplicate cleanly
        first = task_reminders.run_once(
            settings=test_settings, upcoming_windows_hours=[24], runtime_status=rt
        )
        second = task_reminders.run_once(
            settings=test_settings, upcoming_windows_hours=[24], runtime_status=rt
        )
        assert first["upcoming_created"] == 1
        assert second["upcoming_created"] == 0
        assert second["duplicates_skipped"] == 1

        # Overlap lock protects against concurrent in-process execution
        acquired = task_reminders._cycle_lock.acquire(blocking=False)
        assert acquired
        try:
            skipped = task_reminders._execute_cycle_safely(
                factory, settings=test_settings, runtime_status=rt
            )
            assert skipped is None
            assert rt.get_reminder_snapshot()["cycles_skipped_overlap"] == 1
        finally:
            task_reminders._cycle_lock.release()

        # Transient OperationalError retries once and recovers
        orig_cycle = TaskReminderService.run_reminder_cycle
        attempts = {"count": 0}

        def _flaky_cycle(*args, **kwargs):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise OperationalError("SELECT 1", {}, RuntimeError("transient blip"))
            return orig_cycle(*args, **kwargs)

        monkeypatch.setattr(TaskReminderService, "run_reminder_cycle", _flaky_cycle)
        recovered_summary = task_reminders._execute_cycle_safely(
            factory, settings=test_settings, runtime_status=rt
        )
        assert recovered_summary is not None
        assert attempts["count"] == 2
        assert rt.get_reminder_snapshot()["consecutive_failures"] == 0
    finally:
        engine.dispose()


def test_invalid_operational_configuration_rejected() -> None:
    with pytest.raises(PydanticValidationError):
        Settings(EXPORT_STALE_JOB_MINUTES=0)

    with pytest.raises(PydanticValidationError):
        Settings(APP_ENV="production", DEBUG=False, DEV_IDENTITY_ENABLED=True)

    with pytest.raises(PydanticValidationError):
        Settings(TASK_REMINDER_UPCOMING_WINDOWS_HOURS="0")


def test_export_failure_does_not_leak_partial_app_error_details(
    test_settings: Settings,
) -> None:
    app = create_app(settings_override=test_settings)
    router = APIRouter()

    @router.get("/_ops/app-503")
    def _app_503():
        raise AppError("Service offline", code="DEPENDENCY_DOWN", status_code=503)

    app.include_router(router)
    with TestClient(app) as c:
        res = c.get("/_ops/app-503")
        assert res.status_code == 503
        assert res.json()["error"]["code"] == "DEPENDENCY_DOWN"
