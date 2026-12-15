"""Add Phase 8 dataset active-version lifecycle tracking and audit event history.

Revision ID: 0007_dataset_lifecycle
Revises: 0006_dashboards_engine
Create Date: 2026-12-20 22:50:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "0007_dataset_lifecycle"
down_revision = "0006_dashboards_engine"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Extend datasets/dataset_versions for explicit active-version tracking & add audit log."""
    with op.batch_alter_table("dataset_versions") as batch_op:
        batch_op.add_column(
            sa.Column(
                "lifecycle_status",
                sa.Enum(
                    "PENDING",
                    "PROCESSING",
                    "READY",
                    "ACTIVE",
                    "SUPERSEDED",
                    "FAILED",
                    "ARCHIVED",
                    name="versionlifecyclestatus",
                    native_enum=False,
                    length=32,
                ),
                nullable=False,
                server_default="PENDING",
            )
        )
        batch_op.add_column(sa.Column("promoted_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("promoted_by", sa.Uuid(), nullable=True))
        batch_op.add_column(sa.Column("promotion_reason", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.create_foreign_key(
            op.f("fk_dataset_versions_promoted_by_users"),
            "users",
            ["promoted_by"],
            ["id"],
            ondelete="RESTRICT",
        )

    op.execute(
        sa.text(
            "UPDATE dataset_versions SET lifecycle_status = CASE processing_status "
            "WHEN 'completed' THEN 'READY' "
            "WHEN 'failed' THEN 'FAILED' "
            "WHEN 'processing' THEN 'PROCESSING' "
            "ELSE 'PENDING' END"
        )
    )

    op.create_index(
        "ix_dataset_versions_dataset_lifecycle",
        "dataset_versions",
        ["dataset_id", "lifecycle_status", "version_number"],
        unique=False,
    )
    op.create_index(
        "ix_dataset_versions_single_active_unique",
        "dataset_versions",
        ["dataset_id"],
        unique=True,
        postgresql_where=sa.text("lifecycle_status = 'ACTIVE'"),
        sqlite_where=sa.text("lifecycle_status = 'ACTIVE'"),
    )

    with op.batch_alter_table("datasets") as batch_op:
        batch_op.add_column(sa.Column("active_version_id", sa.Uuid(), nullable=True))
        batch_op.add_column(
            sa.Column(
                "lifecycle_revision",
                sa.Integer(),
                nullable=False,
                server_default="1",
            )
        )
        batch_op.add_column(sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("archived_by", sa.Uuid(), nullable=True))
        batch_op.create_foreign_key(
            op.f("fk_datasets_archived_by_users"),
            "users",
            ["archived_by"],
            ["id"],
            ondelete="RESTRICT",
        )
        batch_op.create_foreign_key(
            "fk_datasets_active_version",
            "dataset_versions",
            ["workspace_id", "project_id", "id", "active_version_id"],
            ["workspace_id", "project_id", "dataset_id", "id"],
            ondelete="RESTRICT",
        )
    op.create_index(
        op.f("ix_datasets_active_version_id"),
        "datasets",
        ["active_version_id"],
        unique=False,
    )

    op.create_table(
        "dataset_lifecycle_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("dataset_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=True),
        sa.Column(
            "event_type",
            sa.Enum(
                "DATASET_CREATED",
                "VERSION_UPLOADED",
                "VERSION_PROMOTED",
                "VERSION_ROLLED_BACK",
                "VERSION_ARCHIVED",
                "DATASET_ARCHIVED",
                "DATASET_RESTORED",
                "DATASET_DELETION_BLOCKED",
                "DATASET_DELETED",
                "DRAFT_SOURCE_REBOUND",
                name="lifecycleeventtype",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column("actor_id", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.String(length=255), nullable=True),
        sa.Column("previous_state", sa.JSON(), nullable=False),
        sa.Column("resulting_state", sa.JSON(), nullable=False),
        sa.Column("metadata", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name=op.f("fk_dataset_lifecycle_events_actor_id_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id", "dataset_id"],
            ["datasets.workspace_id", "datasets.project_id", "datasets.id"],
            name="fk_lifecycle_events_tenant_dataset",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id", "dataset_id", "version_id"],
            [
                "dataset_versions.workspace_id",
                "dataset_versions.project_id",
                "dataset_versions.dataset_id",
                "dataset_versions.id",
            ],
            name="fk_lifecycle_events_tenant_version",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dataset_lifecycle_events")),
    )
    op.create_index(
        op.f("ix_dataset_lifecycle_events_actor_id"),
        "dataset_lifecycle_events",
        ["actor_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_lifecycle_events_dataset_id"),
        "dataset_lifecycle_events",
        ["dataset_id"],
        unique=False,
    )
    op.create_index(
        "ix_dataset_lifecycle_events_dataset_created",
        "dataset_lifecycle_events",
        ["dataset_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_lifecycle_events_event_type"),
        "dataset_lifecycle_events",
        ["event_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_lifecycle_events_project_id"),
        "dataset_lifecycle_events",
        ["project_id"],
        unique=False,
    )
    op.create_index(
        "ix_dataset_lifecycle_events_tenant_type",
        "dataset_lifecycle_events",
        ["workspace_id", "project_id", "dataset_id", "event_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_lifecycle_events_version_id"),
        "dataset_lifecycle_events",
        ["version_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_lifecycle_events_workspace_id"),
        "dataset_lifecycle_events",
        ["workspace_id"],
        unique=False,
    )


def downgrade() -> None:
    """Revert Phase 8 lifecycle audit events and active-version columns."""
    op.drop_index(
        op.f("ix_dataset_lifecycle_events_workspace_id"),
        table_name="dataset_lifecycle_events",
    )
    op.drop_index(
        op.f("ix_dataset_lifecycle_events_version_id"),
        table_name="dataset_lifecycle_events",
    )
    op.drop_index(
        "ix_dataset_lifecycle_events_tenant_type",
        table_name="dataset_lifecycle_events",
    )
    op.drop_index(
        op.f("ix_dataset_lifecycle_events_project_id"),
        table_name="dataset_lifecycle_events",
    )
    op.drop_index(
        op.f("ix_dataset_lifecycle_events_event_type"),
        table_name="dataset_lifecycle_events",
    )
    op.drop_index(
        "ix_dataset_lifecycle_events_dataset_created",
        table_name="dataset_lifecycle_events",
    )
    op.drop_index(
        op.f("ix_dataset_lifecycle_events_dataset_id"),
        table_name="dataset_lifecycle_events",
    )
    op.drop_index(
        op.f("ix_dataset_lifecycle_events_actor_id"),
        table_name="dataset_lifecycle_events",
    )
    op.drop_table("dataset_lifecycle_events")

    op.drop_index(op.f("ix_datasets_active_version_id"), table_name="datasets")
    with op.batch_alter_table("datasets") as batch_op:
        batch_op.drop_constraint("fk_datasets_active_version", type_="foreignkey")
        batch_op.drop_constraint(op.f("fk_datasets_archived_by_users"), type_="foreignkey")
        batch_op.drop_column("archived_by")
        batch_op.drop_column("archived_at")
        batch_op.drop_column("lifecycle_revision")
        batch_op.drop_column("active_version_id")

    op.drop_index(
        "ix_dataset_versions_single_active_unique",
        table_name="dataset_versions",
    )
    op.drop_index(
        "ix_dataset_versions_dataset_lifecycle",
        table_name="dataset_versions",
    )
    with op.batch_alter_table("dataset_versions") as batch_op:
        batch_op.drop_constraint(
            op.f("fk_dataset_versions_promoted_by_users"),
            type_="foreignkey",
        )
        batch_op.drop_column("archived_at")
        batch_op.drop_column("superseded_at")
        batch_op.drop_column("promotion_reason")
        batch_op.drop_column("promoted_by")
        batch_op.drop_column("promoted_at")
        batch_op.drop_column("lifecycle_status")
