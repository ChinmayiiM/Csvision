"""Phase 1 Team & Task Management: tasks, task comments, and immutable task activity events."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0009_team_task_management"
down_revision = "0008_reports_exports_and_sharing"
branch_labels = None
depends_on = None

_TASK_TYPE_ENUM = sa.Enum("GENERAL", "ANALYTICS", name="tasktype", native_enum=False, length=24)
_TASK_PRIORITY_ENUM = sa.Enum(
    "LOW",
    "MEDIUM",
    "HIGH",
    "URGENT",
    name="taskpriority",
    native_enum=False,
    length=24,
)
_TASK_STATUS_ENUM = sa.Enum(
    "PENDING",
    "IN_PROGRESS",
    "SUBMITTED",
    "APPROVED",
    "REJECTED",
    "CANCELLED",
    name="taskstatus",
    native_enum=False,
    length=24,
)
_TASK_STATUS_NULLABLE_ENUM = sa.Enum(
    "PENDING",
    "IN_PROGRESS",
    "SUBMITTED",
    "APPROVED",
    "REJECTED",
    "CANCELLED",
    name="taskstatus",
    native_enum=False,
    length=24,
)
_TASK_RESOURCE_TYPE_ENUM = sa.Enum(
    "DATASET",
    "DATASET_VERSION",
    "DASHBOARD",
    "REPORT",
    name="taskresourcetype",
    native_enum=False,
    length=32,
)
_TASK_EVENT_TYPE_ENUM = sa.Enum(
    "TASK_CREATED",
    "TASK_UPDATED",
    "TASK_ASSIGNED",
    "TASK_PRIORITY_CHANGED",
    "TASK_DEADLINE_CHANGED",
    "TASK_STATUS_CHANGED",
    "TASK_SUBMITTED",
    "TASK_APPROVED",
    "TASK_REJECTED",
    "TASK_CANCELLED",
    "COMMENT_ADDED",
    "COMMENT_UPDATED",
    name="taskeventtype",
    native_enum=False,
    length=48,
)


def upgrade() -> None:
    op.create_table(
        "tasks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("task_type", _TASK_TYPE_ENUM, nullable=False),
        sa.Column("priority", _TASK_PRIORITY_ENUM, nullable=False),
        sa.Column("status", _TASK_STATUS_ENUM, nullable=False),
        sa.Column("progress_percent", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("assignee_id", sa.Uuid(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("submitted_by", sa.Uuid(), nullable=True),
        sa.Column("reviewer_id", sa.Uuid(), nullable=True),
        sa.Column("cancelled_by", sa.Uuid(), nullable=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("submission_note", sa.Text(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("rejection_reason", sa.Text(), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancellation_reason", sa.Text(), nullable=True),
        sa.Column("resource_type", _TASK_RESOURCE_TYPE_ENUM, nullable=True),
        sa.Column("resource_id", sa.Uuid(), nullable=True),
        sa.Column("dataset_id", sa.Uuid(), nullable=True),
        sa.Column("dataset_version_id", sa.Uuid(), nullable=True),
        sa.Column("dashboard_id", sa.Uuid(), nullable=True),
        sa.Column("export_job_id", sa.Uuid(), nullable=True),
        sa.Column("resource_metadata", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_tasks"),
        sa.UniqueConstraint("workspace_id", "id", name="uq_tasks_tenant_ids"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            ondelete="RESTRICT",
            name="fk_tasks_workspace_project",
        ),
        sa.ForeignKeyConstraint(["assignee_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "assignee_id"],
            ["workspace_memberships.workspace_id", "workspace_memberships.user_id"],
            ondelete="RESTRICT",
            name="fk_tasks_assignee_workspace_member",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["submitted_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["reviewer_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["cancelled_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id", "dataset_id"],
            ["datasets.workspace_id", "datasets.project_id", "datasets.id"],
            ondelete="RESTRICT",
            name="fk_tasks_resource_dataset",
        ),
        sa.ForeignKeyConstraint(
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
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id", "dashboard_id"],
            ["dashboards.workspace_id", "dashboards.project_id", "dashboards.id"],
            ondelete="RESTRICT",
            name="fk_tasks_resource_dashboard",
        ),
        sa.ForeignKeyConstraint(["export_job_id"], ["export_jobs.id"], ondelete="RESTRICT"),
        sa.CheckConstraint(
            "progress_percent >= 0 AND progress_percent <= 100",
            name="ck_tasks_progress_range",
        ),
        sa.CheckConstraint(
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
            "AND resource_id IS NOT NULL AND dataset_id IS NOT NULL "
            "AND dataset_version_id = resource_id "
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
        sa.CheckConstraint(
            "task_type != 'ANALYTICS' OR "
            "(project_id IS NOT NULL AND resource_type IS NOT NULL AND resource_id IS NOT NULL)",
            name="ck_tasks_analytics_requires_resource",
        ),
        sa.CheckConstraint(
            "status != 'REJECTED' OR "
            "(rejection_reason IS NOT NULL AND length(trim(rejection_reason)) > 0)",
            name="ck_tasks_rejection_reason",
        ),
        sa.CheckConstraint(
            "status NOT IN ('APPROVED', 'REJECTED') OR ("
            "reviewer_id IS NOT NULL "
            "AND (assignee_id IS NULL OR reviewer_id != assignee_id) "
            "AND (submitted_by IS NULL OR reviewer_id != submitted_by)"
            ")",
            name="ck_tasks_non_self_review",
        ),
    )
    op.create_index("ix_tasks_workspace_id", "tasks", ["workspace_id"])
    op.create_index("ix_tasks_project_id", "tasks", ["project_id"])
    op.create_index("ix_tasks_task_type", "tasks", ["task_type"])
    op.create_index("ix_tasks_priority", "tasks", ["priority"])
    op.create_index("ix_tasks_status", "tasks", ["status"])
    op.create_index("ix_tasks_assignee_id", "tasks", ["assignee_id"])
    op.create_index("ix_tasks_created_by", "tasks", ["created_by"])
    op.create_index("ix_tasks_reviewer_id", "tasks", ["reviewer_id"])
    op.create_index("ix_tasks_due_at", "tasks", ["due_at"])
    op.create_index("ix_tasks_resource_id", "tasks", ["resource_id"])
    op.create_index("ix_tasks_dataset_id", "tasks", ["dataset_id"])
    op.create_index("ix_tasks_dataset_version_id", "tasks", ["dataset_version_id"])
    op.create_index("ix_tasks_dashboard_id", "tasks", ["dashboard_id"])
    op.create_index("ix_tasks_export_job_id", "tasks", ["export_job_id"])
    op.create_index("ix_tasks_ws_status_due", "tasks", ["workspace_id", "status", "due_at"])
    op.create_index("ix_tasks_project_status_due", "tasks", ["project_id", "status", "due_at"])
    op.create_index("ix_tasks_assignee_status_due", "tasks", ["assignee_id", "status", "due_at"])

    op.create_table(
        "task_comments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("author_id", sa.Uuid(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("progress_percent", sa.Integer(), nullable=True),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_task_comments"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "task_id"],
            ["tasks.workspace_id", "tasks.id"],
            ondelete="RESTRICT",
            name="fk_task_comments_tenant_task",
        ),
        sa.ForeignKeyConstraint(["author_id"], ["users.id"], ondelete="RESTRICT"),
        sa.CheckConstraint(
            "progress_percent IS NULL OR (progress_percent >= 0 AND progress_percent <= 100)",
            name="ck_task_comments_progress_range",
        ),
    )
    op.create_index("ix_task_comments_workspace_id", "task_comments", ["workspace_id"])
    op.create_index("ix_task_comments_task_id", "task_comments", ["task_id"])
    op.create_index("ix_task_comments_author_id", "task_comments", ["author_id"])
    op.create_index("ix_task_comments_task_created", "task_comments", ["task_id", "created_at"])

    op.create_table(
        "task_activity_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=False),
        sa.Column("event_type", _TASK_EVENT_TYPE_ENUM, nullable=False),
        sa.Column("from_status", _TASK_STATUS_NULLABLE_ENUM, nullable=True),
        sa.Column("to_status", _TASK_STATUS_NULLABLE_ENUM, nullable=True),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_task_activity_events"),
        sa.UniqueConstraint("task_id", "sequence_number", name="uq_task_events_sequence"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "task_id"],
            ["tasks.workspace_id", "tasks.id"],
            ondelete="RESTRICT",
            name="fk_task_events_tenant_task",
        ),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="RESTRICT"),
    )
    op.create_index(
        "ix_task_activity_events_workspace_id", "task_activity_events", ["workspace_id"]
    )
    op.create_index("ix_task_activity_events_project_id", "task_activity_events", ["project_id"])
    op.create_index("ix_task_activity_events_task_id", "task_activity_events", ["task_id"])
    op.create_index("ix_task_activity_events_actor_id", "task_activity_events", ["actor_id"])
    op.create_index("ix_task_activity_events_event_type", "task_activity_events", ["event_type"])
    op.create_index("ix_task_activity_events_created_at", "task_activity_events", ["created_at"])
    op.create_index(
        "ix_task_events_task_seq", "task_activity_events", ["task_id", "sequence_number"]
    )
    op.create_index(
        "ix_task_events_task_created", "task_activity_events", ["task_id", "created_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_task_events_task_created", table_name="task_activity_events")
    op.drop_index("ix_task_events_task_seq", table_name="task_activity_events")
    op.drop_index("ix_task_activity_events_created_at", table_name="task_activity_events")
    op.drop_index("ix_task_activity_events_event_type", table_name="task_activity_events")
    op.drop_index("ix_task_activity_events_actor_id", table_name="task_activity_events")
    op.drop_index("ix_task_activity_events_task_id", table_name="task_activity_events")
    op.drop_index("ix_task_activity_events_project_id", table_name="task_activity_events")
    op.drop_index("ix_task_activity_events_workspace_id", table_name="task_activity_events")
    op.drop_table("task_activity_events")

    op.drop_index("ix_task_comments_task_created", table_name="task_comments")
    op.drop_index("ix_task_comments_author_id", table_name="task_comments")
    op.drop_index("ix_task_comments_task_id", table_name="task_comments")
    op.drop_index("ix_task_comments_workspace_id", table_name="task_comments")
    op.drop_table("task_comments")

    op.drop_index("ix_tasks_assignee_status_due", table_name="tasks")
    op.drop_index("ix_tasks_project_status_due", table_name="tasks")
    op.drop_index("ix_tasks_ws_status_due", table_name="tasks")
    op.drop_index("ix_tasks_export_job_id", table_name="tasks")
    op.drop_index("ix_tasks_dashboard_id", table_name="tasks")
    op.drop_index("ix_tasks_dataset_version_id", table_name="tasks")
    op.drop_index("ix_tasks_dataset_id", table_name="tasks")
    op.drop_index("ix_tasks_resource_id", table_name="tasks")
    op.drop_index("ix_tasks_due_at", table_name="tasks")
    op.drop_index("ix_tasks_reviewer_id", table_name="tasks")
    op.drop_index("ix_tasks_created_by", table_name="tasks")
    op.drop_index("ix_tasks_assignee_id", table_name="tasks")
    op.drop_index("ix_tasks_status", table_name="tasks")
    op.drop_index("ix_tasks_priority", table_name="tasks")
    op.drop_index("ix_tasks_task_type", table_name="tasks")
    op.drop_index("ix_tasks_project_id", table_name="tasks")
    op.drop_index("ix_tasks_workspace_id", table_name="tasks")
    op.drop_table("tasks")
