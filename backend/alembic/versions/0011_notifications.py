"""Add persistent notifications table and idempotency/tenant constraints."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0011_notifications"
down_revision = "0010_task_optimistic_locking"
branch_labels = None
depends_on = None

_NOTIFICATION_TYPE_ENUM = sa.Enum(
    "TASK_ASSIGNED",
    "TASK_REASSIGNED",
    "TASK_UNASSIGNED",
    "TASK_SUBMITTED",
    "TASK_APPROVED",
    "TASK_REJECTED",
    "TASK_COMMENT_ADDED",
    "TASK_DEADLINE_CHANGED",
    "TASK_CANCELLED",
    "TASK_DUE_SOON",
    "TASK_OVERDUE",
    name="notificationtype",
    native_enum=False,
    length=48,
)


def upgrade() -> None:
    op.create_table(
        "notifications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("recipient_user_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=True),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column("notification_type", _NOTIFICATION_TYPE_ENUM, nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("is_read", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("metadata", sa.JSON(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=180), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_notifications"),
        sa.ForeignKeyConstraint(["recipient_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "recipient_user_id"],
            ["workspace_memberships.workspace_id", "workspace_memberships.user_id"],
            ondelete="RESTRICT",
            name="fk_notifications_recipient_ws_member",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            ondelete="RESTRICT",
            name="fk_notifications_workspace_project",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "task_id"],
            ["tasks.workspace_id", "tasks.id"],
            ondelete="RESTRICT",
            name="fk_notifications_workspace_task",
        ),
        sa.CheckConstraint(
            "(NOT is_read AND read_at IS NULL) OR (is_read AND read_at IS NOT NULL)",
            name="ck_notifications_read_consistency",
        ),
    )

    op.create_index("ix_notifications_recipient_user_id", "notifications", ["recipient_user_id"])
    op.create_index("ix_notifications_workspace_id", "notifications", ["workspace_id"])
    op.create_index("ix_notifications_project_id", "notifications", ["project_id"])
    op.create_index("ix_notifications_task_id", "notifications", ["task_id"])
    op.create_index("ix_notifications_notification_type", "notifications", ["notification_type"])
    op.create_index(
        "ix_notifications_recipient_idempotency_unique",
        "notifications",
        ["recipient_user_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
        sqlite_where=sa.text("idempotency_key IS NOT NULL"),
    )
    op.create_index(
        "ix_notifications_recipient_read_created",
        "notifications",
        ["recipient_user_id", "is_read", "created_at"],
    )
    op.create_index(
        "ix_notifications_recipient_ws_read_created",
        "notifications",
        ["recipient_user_id", "workspace_id", "is_read", "created_at"],
    )
    op.create_index(
        "ix_notifications_recipient_type_created",
        "notifications",
        ["recipient_user_id", "notification_type", "created_at"],
    )
    op.create_index(
        "ix_notifications_ws_task_type",
        "notifications",
        ["workspace_id", "task_id", "notification_type"],
    )


def downgrade() -> None:
    op.drop_index("ix_notifications_ws_task_type", table_name="notifications")
    op.drop_index("ix_notifications_recipient_type_created", table_name="notifications")
    op.drop_index("ix_notifications_recipient_ws_read_created", table_name="notifications")
    op.drop_index("ix_notifications_recipient_read_created", table_name="notifications")
    op.drop_index("ix_notifications_recipient_idempotency_unique", table_name="notifications")
    op.drop_index("ix_notifications_notification_type", table_name="notifications")
    op.drop_index("ix_notifications_task_id", table_name="notifications")
    op.drop_index("ix_notifications_project_id", table_name="notifications")
    op.drop_index("ix_notifications_workspace_id", table_name="notifications")
    op.drop_index("ix_notifications_recipient_user_id", table_name="notifications")
    op.drop_table("notifications")
