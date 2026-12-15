"""Immutable DatasetLifecycleEvent audit model tracking version & dataset transitions."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import JSON, Enum, ForeignKey, ForeignKeyConstraint, Index, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import LifecycleEventType

if TYPE_CHECKING:
    from app.models.dataset import Dataset
    from app.models.user import User


def _event_values(enum_cls: type[LifecycleEventType]) -> list[str]:
    return [member.value for member in enum_cls]


class DatasetLifecycleEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Immutable audit log recording dataset and version lifecycle state changes."""

    __tablename__ = "dataset_lifecycle_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "project_id", "dataset_id"],
            ["datasets.workspace_id", "datasets.project_id", "datasets.id"],
            ondelete="RESTRICT",
            name="fk_lifecycle_events_tenant_dataset",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "project_id", "dataset_id", "version_id"],
            [
                "dataset_versions.workspace_id",
                "dataset_versions.project_id",
                "dataset_versions.dataset_id",
                "dataset_versions.id",
            ],
            ondelete="RESTRICT",
            name="fk_lifecycle_events_tenant_version",
        ),
        Index(
            "ix_dataset_lifecycle_events_dataset_created",
            "dataset_id",
            "created_at",
        ),
        Index(
            "ix_dataset_lifecycle_events_tenant_type",
            "workspace_id",
            "project_id",
            "dataset_id",
            "event_type",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    dataset_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True, index=True
    )
    event_type: Mapped[LifecycleEventType] = mapped_column(
        Enum(
            LifecycleEventType,
            values_callable=_event_values,
            native_enum=False,
            length=48,
            validate_strings=True,
        ),
        nullable=False,
        index=True,
    )
    actor_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    previous_state: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    resulting_state: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSON, nullable=False, default=dict
    )

    dataset: Mapped[Dataset] = relationship(
        "Dataset",
        back_populates="lifecycle_events",
        foreign_keys=[workspace_id, project_id, dataset_id],
        overlaps="lifecycle_events",
    )
    actor: Mapped[User] = relationship("User", foreign_keys=[actor_id])
