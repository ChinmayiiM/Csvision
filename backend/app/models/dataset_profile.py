"""DatasetProfile ORM model storing version-level statistical profiles and quality issues."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import ProfileStatus

if TYPE_CHECKING:
    from app.models.dataset_version import DatasetVersion
    from app.models.user import User


def _status_values(enum_cls: type[ProfileStatus]) -> list[str]:
    return [member.value for member in enum_cls]


class DatasetProfile(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Persisted dataset-level, column-level, and quality report for a DatasetVersion."""

    __tablename__ = "dataset_profiles"
    __table_args__ = (
        UniqueConstraint("dataset_version_id", name="uq_dataset_profiles_version_id"),
        ForeignKeyConstraint(
            ["workspace_id", "project_id", "dataset_id", "dataset_version_id"],
            [
                "dataset_versions.workspace_id",
                "dataset_versions.project_id",
                "dataset_versions.dataset_id",
                "dataset_versions.id",
            ],
            ondelete="RESTRICT",
            name="fk_dataset_profiles_tenant_version",
        ),
        Index(
            "ix_dataset_profiles_project_version_status",
            "project_id",
            "dataset_version_id",
            "status",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    dataset_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    dataset_version_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), nullable=False, index=True
    )
    status: Mapped[ProfileStatus] = mapped_column(
        Enum(
            ProfileStatus,
            values_callable=_status_values,
            native_enum=False,
            length=32,
            validate_strings=True,
        ),
        nullable=False,
        default=ProfileStatus.PENDING,
    )
    total_rows: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    total_columns: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    missing_cells: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    missing_percentage: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    empty_rows: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    duplicate_rows: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    duplicate_row_groups: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    distinct_rows: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    dataset_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    analytical_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    column_type_counts: Mapped[dict[str, int]] = mapped_column(JSON, nullable=False, default=dict)
    columns_with_issues: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    issue_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    column_profiles: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    quality_issues: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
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

    version: Mapped[DatasetVersion] = relationship(
        "DatasetVersion",
        back_populates="profile",
        foreign_keys=[workspace_id, project_id, dataset_id, dataset_version_id],
    )
    creator: Mapped[User] = relationship("User", foreign_keys=[created_by])
