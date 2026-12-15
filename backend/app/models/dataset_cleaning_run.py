"""DatasetCleaningRun ORM model tracking non-destructive cleaning lineage and artifacts."""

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
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import CleaningRunStatus

if TYPE_CHECKING:
    from app.models.dataset_analysis import DatasetAnalysis
    from app.models.dataset_version import DatasetVersion
    from app.models.user import User


def _status_values(enum_cls: type[CleaningRunStatus]) -> list[str]:
    return [member.value for member in enum_cls]


class DatasetCleaningRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Derived non-destructive cleaning execution linked immutably to source DatasetVersion."""

    __tablename__ = "dataset_cleaning_runs"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "project_id",
            "dataset_id",
            "source_version_id",
            "id",
            name="uq_cleaning_runs_tenant_ids",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "project_id", "dataset_id", "source_version_id"],
            [
                "dataset_versions.workspace_id",
                "dataset_versions.project_id",
                "dataset_versions.dataset_id",
                "dataset_versions.id",
            ],
            ondelete="RESTRICT",
            name="fk_cleaning_runs_tenant_version",
        ),
        Index(
            "ix_cleaning_runs_dataset_status_created",
            "dataset_id",
            "status",
            "created_at",
        ),
        Index(
            "ix_cleaning_runs_version_created",
            "source_version_id",
            "created_at",
        ),
        Index(
            "ix_cleaning_runs_active_version_config_unique",
            "source_version_id",
            "config_hash",
            unique=True,
            postgresql_where=text("status IN ('PENDING', 'PROCESSING')"),
            sqlite_where=text("status IN ('PENDING', 'PROCESSING')"),
        ),
        Index(
            "ix_cleaning_runs_version_idempotency_unique",
            "source_version_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
            sqlite_where=text("idempotency_key IS NOT NULL"),
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    dataset_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    source_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), nullable=False, index=True
    )
    status: Mapped[CleaningRunStatus] = mapped_column(
        Enum(
            CleaningRunStatus,
            values_callable=_status_values,
            native_enum=False,
            length=32,
            validate_strings=True,
        ),
        nullable=False,
        default=CleaningRunStatus.PENDING,
    )
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    cleaning_config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    cleaning_summary: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    input_row_count: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    input_column_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_row_count: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    output_column_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_file_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    output_checksum_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    output_storage_key: Mapped[str | None] = mapped_column(String(512), nullable=True, unique=True)
    output_schema_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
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

    source_version: Mapped[DatasetVersion] = relationship(
        "DatasetVersion",
        back_populates="cleaning_runs",
        foreign_keys=[workspace_id, project_id, dataset_id, source_version_id],
    )
    creator: Mapped[User] = relationship("User", foreign_keys=[created_by])
    analyses: Mapped[list[DatasetAnalysis]] = relationship(
        "DatasetAnalysis",
        back_populates="source_cleaning_run",
        foreign_keys=(
            "[DatasetAnalysis.workspace_id, "
            "DatasetAnalysis.project_id, "
            "DatasetAnalysis.dataset_id, "
            "DatasetAnalysis.source_version_id, "
            "DatasetAnalysis.source_cleaning_run_id]"
        ),
        overlaps="analyses,source_version",
        passive_deletes=True,
    )
