"""DatasetAnalysis ORM model persisting analytical lineage and deterministic results."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import AnalysisStatus, AnalysisType

if TYPE_CHECKING:
    from app.models.dataset_cleaning_run import DatasetCleaningRun
    from app.models.dataset_version import DatasetVersion
    from app.models.user import User


def _type_values(enum_cls: type[AnalysisType]) -> list[str]:
    return [member.value for member in enum_cls]


def _status_values(enum_cls: type[AnalysisStatus]) -> list[str]:
    return [member.value for member in enum_cls]


class DatasetAnalysis(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Persisted analytical result tied immutably to a DatasetVersion or CleaningRun."""

    __tablename__ = "dataset_analyses"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "project_id", "dataset_id", "source_version_id"],
            [
                "dataset_versions.workspace_id",
                "dataset_versions.project_id",
                "dataset_versions.dataset_id",
                "dataset_versions.id",
            ],
            ondelete="RESTRICT",
            name="fk_dataset_analyses_tenant_version",
        ),
        ForeignKeyConstraint(
            [
                "workspace_id",
                "project_id",
                "dataset_id",
                "source_version_id",
                "source_cleaning_run_id",
            ],
            [
                "dataset_cleaning_runs.workspace_id",
                "dataset_cleaning_runs.project_id",
                "dataset_cleaning_runs.dataset_id",
                "dataset_cleaning_runs.source_version_id",
                "dataset_cleaning_runs.id",
            ],
            ondelete="RESTRICT",
            name="fk_dataset_analyses_tenant_cleaning_run",
        ),
        Index(
            "ix_dataset_analyses_dataset_status_created",
            "dataset_id",
            "status",
            "created_at",
        ),
        Index(
            "ix_dataset_analyses_version_run_type",
            "source_version_id",
            "source_cleaning_run_id",
            "analysis_type",
        ),
        Index(
            "ix_dataset_analyses_active_config_unique",
            "source_version_id",
            "config_hash",
            unique=True,
            postgresql_where=text("status IN ('PENDING', 'PROCESSING')"),
            sqlite_where=text("status IN ('PENDING', 'PROCESSING')"),
        ),
        Index(
            "ix_dataset_analyses_dataset_idempotency_unique",
            "dataset_id",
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
    source_cleaning_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True, index=True
    )
    analysis_type: Mapped[AnalysisType] = mapped_column(
        Enum(
            AnalysisType,
            values_callable=_type_values,
            native_enum=False,
            length=48,
            validate_strings=True,
        ),
        nullable=False,
        index=True,
    )
    analysis_name: Mapped[str] = mapped_column(String(200), nullable=False)
    analysis_config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source_checksum_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    engine_name: Mapped[str] = mapped_column(String(64), nullable=False, default="duckdb")
    engine_version: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[AnalysisStatus] = mapped_column(
        Enum(
            AnalysisStatus,
            values_callable=_status_values,
            native_enum=False,
            length=32,
            validate_strings=True,
        ),
        nullable=False,
        default=AnalysisStatus.PENDING,
    )
    result_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    result_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    result_storage_key: Mapped[str | None] = mapped_column(String(512), nullable=True, unique=True)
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
        back_populates="analyses",
        foreign_keys=[workspace_id, project_id, dataset_id, source_version_id],
        overlaps="source_cleaning_run",
    )
    source_cleaning_run: Mapped[DatasetCleaningRun | None] = relationship(
        "DatasetCleaningRun",
        back_populates="analyses",
        foreign_keys=[
            workspace_id,
            project_id,
            dataset_id,
            source_version_id,
            source_cleaning_run_id,
        ],
        overlaps="source_version",
    )
    creator: Mapped[User] = relationship("User", foreign_keys=[created_by])
