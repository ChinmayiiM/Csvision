"""Task ORM model supporting workspace/project general and analytics-linked tasks."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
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
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import TaskPriority, TaskResourceType, TaskStatus, TaskType

if TYPE_CHECKING:
    from app.models.task_activity_event import TaskActivityEvent
    from app.models.task_comment import TaskComment
    from app.models.user import User


def _type_values(enum_cls: type[TaskType]) -> list[str]:
    return [member.value for member in enum_cls]


def _priority_values(enum_cls: type[TaskPriority]) -> list[str]:
    return [member.value for member in enum_cls]


def _status_values(enum_cls: type[TaskStatus]) -> list[str]:
    return [member.value for member in enum_cls]


def _resource_values(enum_cls: type[TaskResourceType]) -> list[str]:
    return [member.value for member in enum_cls]


class Task(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Multi-tenant task record with strict workflow state and typed resource bindings."""

    __tablename__ = "tasks"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id", name="uq_tasks_tenant_ids"),
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            ondelete="RESTRICT",
            name="fk_tasks_workspace_project",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "assignee_id"],
            ["workspace_memberships.workspace_id", "workspace_memberships.user_id"],
            ondelete="RESTRICT",
            name="fk_tasks_assignee_workspace_member",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "project_id", "dataset_id"],
            ["datasets.workspace_id", "datasets.project_id", "datasets.id"],
            ondelete="RESTRICT",
            name="fk_tasks_resource_dataset",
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
            name="fk_tasks_resource_dataset_version",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "project_id", "dashboard_id"],
            ["dashboards.workspace_id", "dashboards.project_id", "dashboards.id"],
            ondelete="RESTRICT",
            name="fk_tasks_resource_dashboard",
        ),
        CheckConstraint(
            "progress_percent >= 0 AND progress_percent <= 100",
            name="ck_tasks_progress_range",
        ),
        CheckConstraint(
            "version_number >= 1",
            name="ck_tasks_version_positive",
        ),
        CheckConstraint(
            "("
            "resource_type IS NULL AND resource_id IS NULL "
            "AND dataset_id IS NULL AND dataset_version_id IS NULL "
            "AND dashboard_id IS NULL AND export_job_id IS NULL"
            ") OR ("
            "project_id IS NOT NULL AND resource_type = 'DATASET' AND resource_id IS NOT NULL "
            "AND dataset_id = resource_id AND dataset_version_id IS NULL "
            "AND dashboard_id IS NULL AND export_job_id IS NULL"
            ") OR ("
            "project_id IS NOT NULL AND resource_type = 'DATASET_VERSION' "
            "AND resource_id IS NOT NULL "
            "AND dataset_id IS NOT NULL AND dataset_version_id = resource_id "
            "AND dashboard_id IS NULL AND export_job_id IS NULL"
            ") OR ("
            "project_id IS NOT NULL AND resource_type = 'DASHBOARD' AND resource_id IS NOT NULL "
            "AND dashboard_id = resource_id AND dataset_id IS NULL "
            "AND dataset_version_id IS NULL AND export_job_id IS NULL"
            ") OR ("
            "project_id IS NOT NULL AND resource_type = 'REPORT' AND resource_id IS NOT NULL "
            "AND export_job_id = resource_id AND dataset_id IS NULL "
            "AND dataset_version_id IS NULL AND dashboard_id IS NULL"
            ")",
            name="ck_tasks_resource_integrity",
        ),
        CheckConstraint(
            "task_type != 'ANALYTICS' OR "
            "(project_id IS NOT NULL AND resource_type IS NOT NULL AND resource_id IS NOT NULL)",
            name="ck_tasks_analytics_requires_resource",
        ),
        CheckConstraint(
            "status != 'REJECTED' OR "
            "(rejection_reason IS NOT NULL AND length(trim(rejection_reason)) > 0)",
            name="ck_tasks_rejection_reason",
        ),
        CheckConstraint(
            "status NOT IN ('APPROVED', 'REJECTED') OR ("
            "reviewer_id IS NOT NULL "
            "AND (assignee_id IS NULL OR reviewer_id != assignee_id) "
            "AND (submitted_by IS NULL OR reviewer_id != submitted_by)"
            ")",
            name="ck_tasks_non_self_review",
        ),
        Index("ix_tasks_ws_status_due", "workspace_id", "status", "due_at"),
        Index("ix_tasks_ws_creator_created", "workspace_id", "created_by", "created_at"),
        Index("ix_tasks_ws_created_at", "workspace_id", "created_at"),
        Index("ix_tasks_project_status_due", "project_id", "status", "due_at"),
        Index("ix_tasks_assignee_status_due", "assignee_id", "status", "due_at"),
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
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    task_type: Mapped[TaskType] = mapped_column(
        Enum(
            TaskType,
            values_callable=_type_values,
            native_enum=False,
            length=24,
            validate_strings=True,
        ),
        nullable=False,
        default=TaskType.GENERAL,
        index=True,
    )
    priority: Mapped[TaskPriority] = mapped_column(
        Enum(
            TaskPriority,
            values_callable=_priority_values,
            native_enum=False,
            length=24,
            validate_strings=True,
        ),
        nullable=False,
        default=TaskPriority.MEDIUM,
        index=True,
    )
    status: Mapped[TaskStatus] = mapped_column(
        Enum(
            TaskStatus,
            values_callable=_status_values,
            native_enum=False,
            length=24,
            validate_strings=True,
        ),
        nullable=False,
        default=TaskStatus.PENDING,
        index=True,
    )
    progress_percent: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    assignee_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    cancelled_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )

    due_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submission_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancellation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    resource_type: Mapped[TaskResourceType | None] = mapped_column(
        Enum(
            TaskResourceType,
            values_callable=_resource_values,
            native_enum=False,
            length=32,
            validate_strings=True,
        ),
        nullable=True,
    )
    resource_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True, index=True
    )
    dataset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True, index=True
    )
    dataset_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True, index=True
    )
    dashboard_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True, index=True
    )
    export_job_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("export_jobs.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    resource_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    assignee: Mapped[User | None] = relationship("User", foreign_keys=[assignee_id])
    creator: Mapped[User] = relationship("User", foreign_keys=[created_by])
    submitter: Mapped[User | None] = relationship("User", foreign_keys=[submitted_by])
    reviewer: Mapped[User | None] = relationship("User", foreign_keys=[reviewer_id])
    comments: Mapped[list[TaskComment]] = relationship(
        "TaskComment",
        back_populates="task",
        order_by="TaskComment.created_at",
    )
    activity_events: Mapped[list[TaskActivityEvent]] = relationship(
        "TaskActivityEvent",
        back_populates="task",
        order_by="TaskActivityEvent.created_at",
    )
