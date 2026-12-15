"""Phase 2 Team & Task Management: task optimistic locking version_number & creator indexes."""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0010_task_optimistic_locking"
down_revision = "0009_team_task_management"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("tasks") as batch_op:
        batch_op.add_column(
            sa.Column("version_number", sa.Integer(), nullable=False, server_default="1")
        )
        batch_op.create_check_constraint(
            "ck_tasks_version_positive",
            "version_number >= 1",
        )

    op.create_index(
        "ix_tasks_ws_creator_created",
        "tasks",
        ["workspace_id", "created_by", "created_at"],
    )
    op.create_index(
        "ix_tasks_ws_created_at",
        "tasks",
        ["workspace_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_tasks_ws_created_at", table_name="tasks")
    op.drop_index("ix_tasks_ws_creator_created", table_name="tasks")

    with op.batch_alter_table("tasks") as batch_op:
        batch_op.drop_constraint("ck_tasks_version_positive", type_="check")
        batch_op.drop_column("version_number")
