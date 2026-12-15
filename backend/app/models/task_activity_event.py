"""Append-only TaskActivityEvent ORM model recording task lifecycle & audit trail."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, UUIDPrimaryKeyMixin
from app.models.enums import TaskEventType, TaskStatus

if TYPE_CHECKING:
    from app.models.task import Task
    from app.models.user import User


def _event_values(enum_cls: type[TaskEventType]) -> list[str]:
    return [member.value for member in enum_cls]


def _status_values(enum_cls: type[TaskStatus]) -> list[str]:
    return [member.value for member in enum_cls]


class TaskActivityEvent(UUIDPrimaryKeyMixin, Base):
    """Immutable audit log of task assignments, transitions, reviews, and comments."""

    __tablename__ = "task_activity_events"
    __table_args__ = (
        UniqueConstraint("task_id", "sequence_number", name="uq_task_events_sequence"),
        ForeignKeyConstraint(
            ["workspace_id", "task_id"],
            ["tasks.workspace_id", "tasks.id"],
            ondelete="RESTRICT",
            name="fk_task_events_tenant_task",
        ),
        Index("ix_task_events_task_seq", "task_id", "sequence_number"),
        Index("ix_task_events_task_created", "task_id", "created_at"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True, index=True
    )
    task_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    actor_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    event_type: Mapped[TaskEventType] = mapped_column(
        Enum(
            TaskEventType,
            values_callable=_event_values,
            native_enum=False,
            length=48,
            validate_strings=True,
        ),
        nullable=False,
        index=True,
    )
    from_status: Mapped[TaskStatus | None] = mapped_column(
        Enum(
            TaskStatus,
            values_callable=_status_values,
            native_enum=False,
            length=24,
            validate_strings=True,
        ),
        nullable=True,
    )
    to_status: Mapped[TaskStatus | None] = mapped_column(
        Enum(
            TaskStatus,
            values_callable=_status_values,
            native_enum=False,
            length=24,
            validate_strings=True,
        ),
        nullable=True,
    )
    details: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
        nullable=False,
        index=True,
    )

    task: Mapped[Task] = relationship("Task", back_populates="activity_events")
    actor: Mapped[User] = relationship("User", foreign_keys=[actor_id])
