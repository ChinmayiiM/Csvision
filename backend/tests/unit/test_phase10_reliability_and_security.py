"""Phase 10 unit tests for PostgreSQL DDL compilation, logging redaction, caching & safety."""

from __future__ import annotations

import io
import json
import logging
import time
import uuid
from pathlib import Path
from unittest.mock import patch

import app.models  # noqa: F401 - register all ORM tables
import duckdb
import pytest
from app.core.config import Settings
from app.core.exceptions import AppError, ConflictError
from app.core.logging import (
    ConsoleLogFormatter,
    JsonLogFormatter,
    RequestIdFilter,
    scrub_sensitive_text,
)
from app.db.base import Base
from app.models.dashboard import Dashboard
from app.models.dataset import Dataset
from app.models.dataset_cleaning_run import DatasetCleaningRun
from app.models.dataset_version import DatasetVersion
from app.models.enums import (
    CleaningRunStatus,
    DatasetStatus,
    MembershipStatus,
    ProjectRole,
    UserStatus,
    VersionLifecycleStatus,
    VersionProcessingStatus,
    WorkspaceRole,
)
from app.models.export_job import ExportJob
from app.models.notification import Notification
from app.models.project import Project
from app.models.project_membership import ProjectMembership
from app.models.user import User
from app.models.workspace import Workspace
from app.models.workspace_membership import WorkspaceMembership
from app.services.analytics_source import resolve_analytical_source
from app.services.permission_service import ActorIdentity, ProjectPermission
from app.services.share_rate_limiter import PublicShareRateLimiter
from app.storage.local import LocalFilesystemStorage
from app.utils.duckdb_helpers import duckdb_connection, execute_duckdb_fetchall
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.schema import CreateIndex, CreateTable


def test_postgresql_ddl_and_partial_indexes_and_for_update_compile_cleanly() -> None:
    pg_dialect = postgresql.dialect()
    tables = list(Base.metadata.sorted_tables)
    assert len(tables) == 24
    assert {"tasks", "task_comments", "task_activity_events", "notifications"}.issubset(
        {table.name for table in tables}
    )

    partial_indexes: set[str] = set()
    for table in tables:
        table_sql = str(CreateTable(table).compile(dialect=pg_dialect))
        assert f"CREATE TABLE {table.name}" in table_sql
        for idx in table.indexes:
            idx_sql = str(CreateIndex(idx).compile(dialect=pg_dialect))
            assert f"CREATE {'UNIQUE ' if idx.unique else ''}INDEX" in idx_sql
            if "WHERE" in idx_sql:
                partial_indexes.add(idx.name)

    assert {
        "ix_dashboards_project_active_name_unique",
        "ix_dataset_versions_single_active_unique",
        "ix_cleaning_runs_version_idempotency_unique",
        "ix_cleaning_runs_active_version_config_unique",
        "ix_dataset_jobs_active_version_unique",
        "ix_dataset_analyses_dataset_idempotency_unique",
        "ix_dataset_analyses_active_config_unique",
        "ix_export_jobs_actor_idempotency_unique",
        "ix_notifications_recipient_idempotency_unique",
    }.issubset(partial_indexes)

    # Confirm FOR UPDATE queries never combine outer joins in PostgreSQL dialect.
    for stmt in (
        select(Dashboard)
        .where(Dashboard.id == uuid.uuid4())
        .options(selectinload(Dashboard.widgets))
        .with_for_update(),
        select(Dataset).where(Dataset.id == uuid.uuid4()).with_for_update(),
        select(ExportJob).where(ExportJob.id == uuid.uuid4()).with_for_update(),
        select(Notification).where(Notification.id == uuid.uuid4()).with_for_update(),
    ):
        compiled = str(stmt.compile(dialect=pg_dialect))
        assert "FOR UPDATE" in compiled
        assert "LEFT OUTER JOIN" not in compiled


def test_share_rate_limiter_enforces_limit_prunes_stale_and_caps_buckets() -> None:
    limiter = PublicShareRateLimiter(max_buckets=3)

    limiter.check_and_record("share:ip1", limit_per_minute=2)
    limiter.check_and_record("share:ip1", limit_per_minute=2)
    with pytest.raises(AppError) as limit_exc:
        limiter.check_and_record("share:ip1", limit_per_minute=2)
    assert limit_exc.value.status_code == 429
    assert limit_exc.value.code == "RATE_LIMIT_EXCEEDED"

    # Adding further clients must never exceed max_buckets (evicting LRU cleanly).
    limiter.check_and_record("share:ip2", limit_per_minute=2)
    limiter.check_and_record("share:ip3", limit_per_minute=2)
    limiter.check_and_record("share:ip4", limit_per_minute=2)
    limiter.check_and_record("share:ip5", limit_per_minute=2)
    assert limiter.bucket_count() == 3

    # Stale keys expire lazily even without reaching bucket cap
    stale_limiter = PublicShareRateLimiter(max_buckets=5)
    with patch("app.services.share_rate_limiter.time.monotonic", return_value=1000.0):
        stale_limiter.check_and_record("share:old_client", limit_per_minute=2)
    with patch("app.services.share_rate_limiter.time.monotonic", return_value=1065.0):
        stale_limiter.check_and_record("share:new_client", limit_per_minute=2)
    assert stale_limiter.bucket_count() == 1
    assert "share:old_client" not in stale_limiter._buckets


def test_log_formatters_scrub_credentials_tokens_and_storage_keys() -> None:
    raw = (
        "Failed postgresql+psycopg2://analytics:SuperSecret99@db.internal:5432/prod "
        "with Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9 "
        "and GET /api/v1/shared/dashboards/secretTokenValue1234567890"
    )
    cleaned = scrub_sensitive_text(raw)
    assert "SuperSecret99" not in cleaned
    assert "eyJhbGci" not in cleaned
    assert "secretTokenValue1234567890" not in cleaned
    assert "://analytics:***@" in cleaned
    assert "Bearer [REDACTED]" in cleaned
    assert "/shared/dashboards/[REDACTED]" in cleaned

    json_fmt = JsonLogFormatter()
    console_fmt = ConsoleLogFormatter()
    rec_filter = RequestIdFilter()

    try:
        raise RuntimeError(raw)
    except RuntimeError as exc:
        record = logging.LogRecord(
            name="app.test",
            level=logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg="Operation error on %s",
            args=("/api/v1/shared/dashboards/secretTokenValue1234567890",),
            exc_info=(type(exc), exc, exc.__traceback__),
        )
        record.path = "/api/v1/shared/dashboards/secretTokenValue1234567890"
        record.storage_key = "workspaces/123/projects/456/secret.csv"
        record.auth_token = "tok_abcdef1234567890"
        rec_filter.filter(record)

        json_line = json.loads(json_fmt.format(record))
        console_line = console_fmt.format(record)

        for secret in (
            "SuperSecret99",
            "secretTokenValue1234567890",
            "tok_abcdef1234567890",
            "workspaces/123/projects/456/secret.csv",
        ):
            assert secret not in json.dumps(json_line)
            assert secret not in console_line
        assert json_line["context"]["storage_key"] == "[REDACTED]"
        assert json_line["context"]["auth_token"] == "[REDACTED]"


def test_duckdb_query_timeout_interrupts_cleanly_and_cleans_spill_dir(tmp_path: Path) -> None:
    temp_dir = tmp_path / "duck_tmp"
    with duckdb_connection(temp_dir, memory_limit="64MB", threads=1) as conn:
        spill_dirs = list(temp_dir.glob("duckdb_work_*"))
        assert len(spill_dirs) == 1
        with pytest.raises(AppError) as timeout_exc:
            # Expensive self-cross-join exceeding tiny 0.05s wall-clock deadline
            execute_duckdb_fetchall(
                conn,
                "SELECT COUNT(*) FROM range(100000) a CROSS JOIN range(100000) b",
                timeout_seconds=0.05,
            )
        assert timeout_exc.value.code == "ANALYTICAL_QUERY_TIMEOUT"
        assert timeout_exc.value.status_code == 504
        # Wait briefly if timer just fired; subsequent quick query still runs clean
        time.sleep(0.02)
        quick = execute_duckdb_fetchall(conn, "SELECT 42", timeout_seconds=2.0)
        assert quick == [(42,)]

    assert list(temp_dir.glob("duckdb_work_*")) == []


def test_cleaned_parquet_tampering_detected_by_source_resolver(
    db_session: Session,
    test_settings: Settings,
) -> None:
    storage = LocalFilesystemStorage(test_settings.LOCAL_STORAGE_PATH)
    user = User(email="sec@test.local", full_name="Sec User", status=UserStatus.ACTIVE)
    ws = Workspace(name="Sec WS", slug="sec-ws")
    db_session.add_all([user, ws])
    db_session.flush()
    db_session.add(
        WorkspaceMembership(
            workspace_id=ws.id,
            user_id=user.id,
            workspace_role=WorkspaceRole.OWNER,
            status=MembershipStatus.ACTIVE,
        )
    )
    proj = Project(workspace_id=ws.id, name="Sec P", slug="sec-p", created_by=user.id)
    db_session.add(proj)
    db_session.flush()
    db_session.add(
        ProjectMembership(
            workspace_id=ws.id,
            project_id=proj.id,
            user_id=user.id,
            role=ProjectRole.ADMIN,
            status=MembershipStatus.ACTIVE,
        )
    )
    ds = Dataset(
        workspace_id=ws.id,
        project_id=proj.id,
        name="Integrity DS",
        status=DatasetStatus.ACTIVE,
        created_by=user.id,
    )
    db_session.add(ds)
    db_session.flush()

    raw_meta = storage.save_stream(
        f"workspaces/{ws.id}/projects/{proj.id}/datasets/{ds.id}/raw.csv",
        io.BytesIO(b"id,val\n1,10\n"),
    )
    pq_path = test_settings.CSV_TEMP_DIR / "sample.parquet"
    pq_path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(":memory:")
    con.execute(f"COPY (SELECT 1 AS id, 10 AS val) TO '{pq_path.as_posix()}' (FORMAT PARQUET)")
    con.close()
    with pq_path.open("rb") as fh:
        orig_pq_meta = storage.save_stream(
            f"workspaces/{ws.id}/projects/{proj.id}/datasets/{ds.id}/orig.parquet", fh
        )
    with pq_path.open("rb") as fh:
        cleaned_pq_meta = storage.save_stream(
            f"workspaces/{ws.id}/projects/{proj.id}/datasets/{ds.id}/cleaned.parquet", fh
        )

    ver = DatasetVersion(
        workspace_id=ws.id,
        project_id=proj.id,
        dataset_id=ds.id,
        version_number=1,
        original_filename="sample.csv",
        raw_storage_key=raw_meta.key,
        analytical_storage_key=orig_pq_meta.key,
        file_size=raw_meta.size_bytes,
        checksum_sha256=raw_meta.sha256,
        detected_encoding="utf-8",
        detected_delimiter=",",
        has_header=True,
        processing_status=VersionProcessingStatus.COMPLETED,
        lifecycle_status=VersionLifecycleStatus.READY,
        schema_metadata={"columns": [{"name": "id"}, {"name": "val"}]},
        created_by=user.id,
    )
    db_session.add(ver)
    db_session.flush()
    run = DatasetCleaningRun(
        workspace_id=ws.id,
        project_id=proj.id,
        dataset_id=ds.id,
        source_version_id=ver.id,
        status=CleaningRunStatus.COMPLETED,
        config_hash="0" * 64,
        cleaning_config={"operations": []},
        output_storage_key=cleaned_pq_meta.key,
        output_file_size=cleaned_pq_meta.size_bytes,
        output_checksum_sha256=cleaned_pq_meta.sha256,
        output_schema_metadata={"columns": [{"name": "id"}, {"name": "val"}]},
        created_by=user.id,
    )
    db_session.add(run)
    db_session.commit()

    actor = ActorIdentity(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        status=user.status,
        auth_mode="development_fixed",
    )

    # Valid cleaned parquet passes
    ok = resolve_analytical_source(
        db_session,
        actor,
        storage,
        dataset_id=ds.id,
        version_id=ver.id,
        cleaning_run_id=run.id,
        permission=ProjectPermission.INSPECT_DATA,
    )
    assert ok.source_checksum_sha256 == cleaned_pq_meta.sha256

    # Simulate underlying artifact corruption/tampering on disk
    storage.save_stream(cleaned_pq_meta.key, io.BytesIO(b"CORRUPTED_BYTES"), overwrite=True)
    with pytest.raises(ConflictError) as tamper_exc:
        resolve_analytical_source(
            db_session,
            actor,
            storage,
            dataset_id=ds.id,
            version_id=ver.id,
            cleaning_run_id=run.id,
            permission=ProjectPermission.INSPECT_DATA,
        )
    assert tamper_exc.value.details["code"] == "SOURCE_CHECKSUM_MISMATCH"


def test_production_config_guardrails_still_reject_unsafe_settings() -> None:
    with pytest.raises(PydanticValidationError):
        Settings(
            APP_ENV="production",
            DATABASE_URL="postgresql+psycopg2://user:pw@db/prod",
            DEV_IDENTITY_ENABLED=True,
        )
    with pytest.raises(PydanticValidationError):
        Settings(
            APP_ENV="production",
            DATABASE_URL="sqlite:///./bad.db",
            DEV_IDENTITY_ENABLED=False,
        )
    with pytest.raises(PydanticValidationError):
        Settings(
            APP_ENV="production",
            DATABASE_URL="postgresql+psycopg2://user:pw@db/prod",
            ALLOWED_ORIGINS=["*"],
        )
