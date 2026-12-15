"""DatasetProcessingJob ORM model tracking ingestion execution and failure telemetry."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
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
from app.models.enums import JobStatus

if TYPE_CHECKING:
    from app.models.dataset import Dataset
    from app.models.dataset_version import DatasetVersion
    from app.models.user import User


def _status_values(enum_cls: type[JobStatus]) -> list[str]:
    return [member.value for member in enum_cls]


class DatasetProcessingJob(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Persisted ingestion processing job scoped strictly to workspace and project."""

    __tablename__ = "dataset_processing_jobs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            ondelete="RESTRICT",
            name="fk_dataset_jobs_workspace_project",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "project_id", "dataset_id"],
            ["datasets.workspace_id", "datasets.project_id", "datasets.id"],
            ondelete="RESTRICT",
            name="fk_dataset_jobs_tenant_dataset",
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
            name="fk_dataset_jobs_tenant_version",
        ),
        Index(
            "ix_dataset_jobs_project_status_created",
            "project_id",
            "status",
            "created_at",
        ),
        Index(
            "ix_dataset_jobs_version_status",
            "dataset_version_id",
            "status",
        ),
        Index(
            "ix_dataset_jobs_active_version_unique",
            "dataset_version_id",
            unique=True,
            postgresql_where=text(
                "dataset_version_id IS NOT NULL "
                "AND status IN ('PENDING', 'UPLOADING', 'PROCESSING')"
            ),
            sqlite_where=text(
                "dataset_version_id IS NOT NULL "
                "AND status IN ('PENDING', 'UPLOADING', 'PROCESSING')"
            ),
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    dataset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True, index=True
    )
    dataset_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True, index=True
    )
    status: Mapped[JobStatus] = mapped_column(
        Enum(
            JobStatus,
            values_callable=_status_values,
            native_enum=False,
            length=32,
            validate_strings=True,
        ),
        nullable=False,
        default=JobStatus.PENDING,
    )
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    dataset: Mapped[Dataset | None] = relationship(
        "Dataset",
        back_populates="jobs",
        foreign_keys=[workspace_id, project_id, dataset_id],
        overlaps="version",
    )
    version: Mapped[DatasetVersion | None] = relationship(
        "DatasetVersion",
        back_populates="jobs",
        foreign_keys=[workspace_id, project_id, dataset_id, dataset_version_id],
        overlaps="dataset,jobs",
    )
    creator: Mapped[User] = relationship("User", foreign_keys=[created_by])
