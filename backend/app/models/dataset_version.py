"""DatasetVersion ORM model tracking immutable raw CSV uploads and Parquet snapshots."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import VersionLifecycleStatus, VersionProcessingStatus

if TYPE_CHECKING:
    from app.models.dataset import Dataset
    from app.models.dataset_analysis import DatasetAnalysis
    from app.models.dataset_cleaning_run import DatasetCleaningRun
    from app.models.dataset_job import DatasetProcessingJob
    from app.models.dataset_profile import DatasetProfile
    from app.models.user import User


def _status_values(enum_cls: type[VersionProcessingStatus]) -> list[str]:
    return [member.value for member in enum_cls]


def _lifecycle_values(enum_cls: type[VersionLifecycleStatus]) -> list[str]:
    return [member.value for member in enum_cls]


class DatasetVersion(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Immutable version snapshot of an uploaded dataset and inferred schema."""

    __tablename__ = "dataset_versions"
    __table_args__ = (
        UniqueConstraint(
            "dataset_id",
            "version_number",
            name="uq_dataset_versions_dataset_id_version_number",
        ),
        UniqueConstraint(
            "workspace_id",
            "project_id",
            "dataset_id",
            "id",
            name="uq_dataset_versions_tenant_ids",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "project_id", "dataset_id"],
            ["datasets.workspace_id", "datasets.project_id", "datasets.id"],
            ondelete="RESTRICT",
            name="fk_dataset_versions_tenant_dataset",
        ),
        Index("ix_dataset_versions_dataset_checksum", "dataset_id", "checksum_sha256"),
        Index("ix_dataset_versions_project_status", "project_id", "processing_status"),
        Index(
            "ix_dataset_versions_dataset_lifecycle",
            "dataset_id",
            "lifecycle_status",
            "version_number",
        ),
        Index(
            "ix_dataset_versions_single_active_unique",
            "dataset_id",
            unique=True,
            postgresql_where=text("lifecycle_status = 'ACTIVE'"),
            sqlite_where=text("lifecycle_status = 'ACTIVE'"),
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    dataset_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    raw_storage_key: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    analytical_storage_key: Mapped[str | None] = mapped_column(
        String(512), nullable=True, unique=True
    )
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    checksum_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    detected_encoding: Mapped[str] = mapped_column(String(32), nullable=False)
    detected_delimiter: Mapped[str] = mapped_column(String(8), nullable=False)
    has_header: Mapped[bool] = mapped_column(Boolean, nullable=False)
    row_count: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    column_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    schema_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    warnings_metadata: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    processing_status: Mapped[VersionProcessingStatus] = mapped_column(
        Enum(
            VersionProcessingStatus,
            values_callable=_status_values,
            native_enum=False,
            length=32,
            validate_strings=True,
        ),
        nullable=False,
        default=VersionProcessingStatus.PENDING,
    )
    lifecycle_status: Mapped[VersionLifecycleStatus] = mapped_column(
        Enum(
            VersionLifecycleStatus,
            values_callable=_lifecycle_values,
            native_enum=False,
            length=32,
            validate_strings=True,
        ),
        nullable=False,
        default=VersionLifecycleStatus.PENDING,
    )
    promoted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    promoted_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    promotion_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    dataset: Mapped[Dataset] = relationship(
        "Dataset",
        back_populates="versions",
        foreign_keys=[workspace_id, project_id, dataset_id],
        overlaps="active_version",
    )
    creator: Mapped[User] = relationship("User", foreign_keys=[created_by])
    promoter: Mapped[User | None] = relationship("User", foreign_keys=[promoted_by])
    jobs: Mapped[list[DatasetProcessingJob]] = relationship(
        "DatasetProcessingJob",
        back_populates="version",
        foreign_keys=(
            "[DatasetProcessingJob.workspace_id, "
            "DatasetProcessingJob.project_id, "
            "DatasetProcessingJob.dataset_id, "
            "DatasetProcessingJob.dataset_version_id]"
        ),
        overlaps="jobs,dataset",
        passive_deletes=True,
    )
    profile: Mapped[DatasetProfile | None] = relationship(
        "DatasetProfile",
        back_populates="version",
        uselist=False,
        foreign_keys=(
            "[DatasetProfile.workspace_id, "
            "DatasetProfile.project_id, "
            "DatasetProfile.dataset_id, "
            "DatasetProfile.dataset_version_id]"
        ),
        overlaps="jobs,version",
        passive_deletes=True,
    )
    cleaning_runs: Mapped[list[DatasetCleaningRun]] = relationship(
        "DatasetCleaningRun",
        back_populates="source_version",
        foreign_keys=(
            "[DatasetCleaningRun.workspace_id, "
            "DatasetCleaningRun.project_id, "
            "DatasetCleaningRun.dataset_id, "
            "DatasetCleaningRun.source_version_id]"
        ),
        overlaps="jobs,profile,version",
        passive_deletes=True,
    )
    analyses: Mapped[list[DatasetAnalysis]] = relationship(
        "DatasetAnalysis",
        back_populates="source_version",
        foreign_keys=(
            "[DatasetAnalysis.workspace_id, "
            "DatasetAnalysis.project_id, "
            "DatasetAnalysis.dataset_id, "
            "DatasetAnalysis.source_version_id]"
        ),
        overlaps="jobs,profile,cleaning_runs,version,source_cleaning_run",
        passive_deletes=True,
    )
