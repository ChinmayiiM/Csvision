"""Dataset ORM model representing a logical structured dataset inside a project."""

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
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import DatasetStatus

if TYPE_CHECKING:
    from app.models.dataset_job import DatasetProcessingJob
    from app.models.dataset_lifecycle_event import DatasetLifecycleEvent
    from app.models.dataset_version import DatasetVersion
    from app.models.project import Project
    from app.models.user import User


def _status_values(enum_cls: type[DatasetStatus]) -> list[str]:
    return [member.value for member in enum_cls]


class Dataset(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Logical dataset container strictly isolated to one workspace and project."""

    __tablename__ = "datasets"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            ondelete="RESTRICT",
            name="fk_datasets_workspace_project",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "project_id", "id", "active_version_id"],
            [
                "dataset_versions.workspace_id",
                "dataset_versions.project_id",
                "dataset_versions.dataset_id",
                "dataset_versions.id",
            ],
            ondelete="RESTRICT",
            use_alter=True,
            name="fk_datasets_active_version",
        ),
        UniqueConstraint(
            "workspace_id",
            "project_id",
            "id",
            name="uq_datasets_workspace_project_id",
        ),
        UniqueConstraint("project_id", "name", name="uq_datasets_project_id_name"),
        Index(
            "ix_datasets_workspace_project_status_created",
            "workspace_id",
            "project_id",
            "status",
            "created_at",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[DatasetStatus] = mapped_column(
        Enum(
            DatasetStatus,
            values_callable=_status_values,
            native_enum=False,
            length=32,
            validate_strings=True,
        ),
        nullable=False,
        default=DatasetStatus.ACTIVE,
        index=True,
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    active_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        nullable=True,
        index=True,
    )
    lifecycle_revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archived_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )

    project: Mapped[Project] = relationship(
        "Project",
        back_populates="datasets",
        foreign_keys=[workspace_id, project_id],
    )
    creator: Mapped[User] = relationship("User", foreign_keys=[created_by])
    archiver: Mapped[User | None] = relationship("User", foreign_keys=[archived_by])
    active_version: Mapped[DatasetVersion | None] = relationship(
        "DatasetVersion",
        primaryjoin=(
            "and_("
            "Dataset.workspace_id == DatasetVersion.workspace_id, "
            "Dataset.project_id == DatasetVersion.project_id, "
            "Dataset.id == DatasetVersion.dataset_id, "
            "Dataset.active_version_id == DatasetVersion.id"
            ")"
        ),
        foreign_keys=(
            "[Dataset.workspace_id, Dataset.project_id, Dataset.id, Dataset.active_version_id]"
        ),
        viewonly=True,
    )
    lifecycle_events: Mapped[list[DatasetLifecycleEvent]] = relationship(
        "DatasetLifecycleEvent",
        back_populates="dataset",
        foreign_keys=(
            "[DatasetLifecycleEvent.workspace_id, "
            "DatasetLifecycleEvent.project_id, "
            "DatasetLifecycleEvent.dataset_id]"
        ),
        order_by="DatasetLifecycleEvent.created_at.desc()",
        passive_deletes=True,
    )
    versions: Mapped[list[DatasetVersion]] = relationship(
        "DatasetVersion",
        back_populates="dataset",
        foreign_keys=(
            "[DatasetVersion.workspace_id, DatasetVersion.project_id, DatasetVersion.dataset_id]"
        ),
        passive_deletes=True,
    )
    jobs: Mapped[list[DatasetProcessingJob]] = relationship(
        "DatasetProcessingJob",
        back_populates="dataset",
        foreign_keys=(
            "[DatasetProcessingJob.workspace_id, "
            "DatasetProcessingJob.project_id, "
            "DatasetProcessingJob.dataset_id]"
        ),
        passive_deletes=True,
    )

    @validates("name")
    def _validate_name(self, _key: str, value: str) -> str:
        return " ".join(value.strip().split())
