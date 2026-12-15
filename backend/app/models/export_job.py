"""ExportJob ORM model tracking bounded report & dataset export execution and retention."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import ExportFormat, ExportJobStatus, ExportSourceType

if TYPE_CHECKING:
    from app.models.user import User


def _format_values(enum_cls: type[ExportFormat]) -> list[str]:
    return [member.value for member in enum_cls]


def _status_values(enum_cls: type[ExportJobStatus]) -> list[str]:
    return [member.value for member in enum_cls]


def _source_values(enum_cls: type[ExportSourceType]) -> list[str]:
    return [member.value for member in enum_cls]


class ExportJob(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Persisted export job and tenant-scoped artifact metadata."""

    __tablename__ = "export_jobs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            ondelete="RESTRICT",
            name="fk_export_jobs_workspace_project",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "project_id", "dataset_id"],
            ["datasets.workspace_id", "datasets.project_id", "datasets.id"],
            ondelete="RESTRICT",
            name="fk_export_jobs_tenant_dataset",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "project_id", "dataset_id", "dataset_version_id"],
            [
                "dataset_versions.workspace_id",
                "dataset_versions.project_id",
                "dataset_versions.dataset_id",
                "dataset_versions.id",
            ],
            ondelete="RESTRICT",
            name="fk_export_jobs_tenant_dataset_version",
        ),
        ForeignKeyConstraint(
            [
                "workspace_id",
                "project_id",
                "dataset_id",
                "dataset_version_id",
                "cleaning_run_id",
            ],
            [
                "dataset_cleaning_runs.workspace_id",
                "dataset_cleaning_runs.project_id",
                "dataset_cleaning_runs.dataset_id",
                "dataset_cleaning_runs.source_version_id",
                "dataset_cleaning_runs.id",
            ],
            ondelete="RESTRICT",
            name="fk_export_jobs_tenant_cleaning_run",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "project_id", "dashboard_id"],
            ["dashboards.workspace_id", "dashboards.project_id", "dashboards.id"],
            ondelete="RESTRICT",
            name="fk_export_jobs_tenant_dashboard",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "project_id", "dashboard_id", "dashboard_revision_id"],
            [
                "dashboard_revisions.workspace_id",
                "dashboard_revisions.project_id",
                "dashboard_revisions.dashboard_id",
                "dashboard_revisions.id",
            ],
            ondelete="RESTRICT",
            name="fk_export_jobs_tenant_dashboard_revision",
        ),
        Index(
            "ix_export_jobs_project_status_created",
            "project_id",
            "status",
            "created_at",
        ),
        Index(
            "ix_export_jobs_expires_at",
            "status",
            "expires_at",
        ),
        Index(
            "ix_export_jobs_actor_idempotency_unique",
            "project_id",
            "requested_by",
            "idempotency_key",
            unique=True,
            postgresql_where=text(
                "idempotency_key IS NOT NULL AND status IN ('PENDING', 'PROCESSING', 'COMPLETED')"
            ),
            sqlite_where=text(
                "idempotency_key IS NOT NULL AND status IN ('PENDING', 'PROCESSING', 'COMPLETED')"
            ),
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    requested_by: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    export_type: Mapped[ExportSourceType] = mapped_column(
        Enum(
            ExportSourceType,
            values_callable=_source_values,
            native_enum=False,
            length=32,
            validate_strings=True,
        ),
        nullable=False,
        index=True,
    )
    report_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    export_format: Mapped[ExportFormat] = mapped_column(
        Enum(
            ExportFormat,
            values_callable=_format_values,
            native_enum=False,
            length=16,
            validate_strings=True,
        ),
        nullable=False,
    )
    snapshot_mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    dataset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True, index=True
    )
    dataset_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True, index=True
    )
    cleaning_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True, index=True
    )
    dashboard_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True, index=True
    )
    dashboard_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True, index=True
    )
    draft_version_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_checksum_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    report_title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    request_config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    lineage_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    execution_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="synchronous")
    status: Mapped[ExportJobStatus] = mapped_column(
        Enum(
            ExportJobStatus,
            values_callable=_status_values,
            native_enum=False,
            length=24,
            validate_strings=True,
        ),
        nullable=False,
        default=ExportJobStatus.PENDING,
        index=True,
    )
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    output_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(128), nullable=False)
    artifact_storage_key: Mapped[str | None] = mapped_column(
        String(512), nullable=True, unique=True
    )
    artifact_size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    artifact_checksum_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    row_count: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    requester: Mapped[User] = relationship("User", foreign_keys=[requested_by])
