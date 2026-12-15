"""Persisted in-app notification ORM model for task events and deadline reminders."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    Uuid,
    false,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import NotificationType

if TYPE_CHECKING:
    from app.models.task import Task
    from app.models.user import User


def _notification_type_values(enum_cls: type[NotificationType]) -> list[str]:
    return [member.value for member in enum_cls]


class Notification(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Tenant-isolated persistent notification targeted at a single workspace member."""

    __tablename__ = "notifications"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "recipient_user_id"],
            ["workspace_memberships.workspace_id", "workspace_memberships.user_id"],
            ondelete="RESTRICT",
            name="fk_notifications_recipient_ws_member",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            ondelete="RESTRICT",
            name="fk_notifications_workspace_project",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "task_id"],
            ["tasks.workspace_id", "tasks.id"],
            ondelete="RESTRICT",
            name="fk_notifications_workspace_task",
        ),
        CheckConstraint(
            "(NOT is_read AND read_at IS NULL) OR (is_read AND read_at IS NOT NULL)",
            name="ck_notifications_read_consistency",
        ),
        Index(
            "ix_notifications_recipient_idempotency_unique",
            "recipient_user_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
            sqlite_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(
            "ix_notifications_recipient_read_created",
            "recipient_user_id",
            "is_read",
            "created_at",
        ),
        Index(
            "ix_notifications_recipient_ws_read_created",
            "recipient_user_id",
            "workspace_id",
            "is_read",
            "created_at",
        ),
        Index(
            "ix_notifications_recipient_type_created",
            "recipient_user_id",
            "notification_type",
            "created_at",
        ),
        Index(
            "ix_notifications_ws_task_type",
            "workspace_id",
            "task_id",
            "notification_type",
        ),
    )

    recipient_user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        nullable=True,
        index=True,
    )
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        nullable=True,
        index=True,
    )
    notification_type: Mapped[NotificationType] = mapped_column(
        Enum(
            NotificationType,
            values_callable=_notification_type_values,
            native_enum=False,
            length=48,
            validate_strings=True,
        ),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    is_read: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=false(),
    )
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        "metadata",
        JSON,
        nullable=False,
        default=dict,
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(180), nullable=True)

    recipient: Mapped[User] = relationship("User", foreign_keys=[recipient_user_id])
    task: Mapped[Task | None] = relationship(
        "Task",
        primaryjoin=(
            "and_(Notification.workspace_id == Task.workspace_id, Notification.task_id == Task.id)"
        ),
        foreign_keys="[Notification.workspace_id, Notification.task_id]",
        viewonly=True,
    )
