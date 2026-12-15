"""Add dataset_profiles and dataset_cleaning_runs tables.

Revision ID: 0004_profiling_quality_cleaning
Revises: 0003_dataset_ingestion_domain
Create Date: 2026-12-20 13:05:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "0004_profiling_quality_cleaning"
down_revision = "0003_dataset_ingestion_domain"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create dataset_profiles and dataset_cleaning_runs tables."""
    op.create_table(
        "dataset_profiles",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("dataset_id", sa.Uuid(), nullable=False),
        sa.Column("dataset_version_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "processing",
                "completed",
                "failed",
                name="profilestatus",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("total_rows", sa.BigInteger(), nullable=False),
        sa.Column("total_columns", sa.Integer(), nullable=False),
        sa.Column("missing_cells", sa.BigInteger(), nullable=False),
        sa.Column("missing_percentage", sa.Float(), nullable=False),
        sa.Column("empty_rows", sa.BigInteger(), nullable=False),
        sa.Column("duplicate_rows", sa.BigInteger(), nullable=False),
        sa.Column("duplicate_row_groups", sa.BigInteger(), nullable=False),
        sa.Column("distinct_rows", sa.BigInteger(), nullable=False),
        sa.Column("dataset_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("analytical_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("column_type_counts", sa.JSON(), nullable=False),
        sa.Column("columns_with_issues", sa.Integer(), nullable=False),
        sa.Column("issue_count", sa.Integer(), nullable=False),
        sa.Column("column_profiles", sa.JSON(), nullable=False),
        sa.Column("quality_issues", sa.JSON(), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=False),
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
            ["created_by"],
            ["users.id"],
            name=op.f("fk_dataset_profiles_created_by_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id", "dataset_id", "dataset_version_id"],
            [
                "dataset_versions.workspace_id",
                "dataset_versions.project_id",
                "dataset_versions.dataset_id",
                "dataset_versions.id",
            ],
            name="fk_dataset_profiles_tenant_version",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dataset_profiles")),
        sa.UniqueConstraint("dataset_version_id", name="uq_dataset_profiles_version_id"),
    )
    op.create_index(
        op.f("ix_dataset_profiles_created_by"),
        "dataset_profiles",
        ["created_by"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_profiles_dataset_id"),
        "dataset_profiles",
        ["dataset_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_profiles_dataset_version_id"),
        "dataset_profiles",
        ["dataset_version_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_profiles_project_id"),
        "dataset_profiles",
        ["project_id"],
        unique=False,
    )
    op.create_index(
        "ix_dataset_profiles_project_version_status",
        "dataset_profiles",
        ["project_id", "dataset_version_id", "status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_profiles_workspace_id"),
        "dataset_profiles",
        ["workspace_id"],
        unique=False,
    )

    op.create_table(
        "dataset_cleaning_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("dataset_id", sa.Uuid(), nullable=False),
        sa.Column("source_version_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "PENDING",
                "PROCESSING",
                "COMPLETED",
                "FAILED",
                name="cleaningrunstatus",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("config_hash", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("cleaning_config", sa.JSON(), nullable=False),
        sa.Column("cleaning_summary", sa.JSON(), nullable=True),
        sa.Column("input_row_count", sa.BigInteger(), nullable=True),
        sa.Column("input_column_count", sa.Integer(), nullable=True),
        sa.Column("output_row_count", sa.BigInteger(), nullable=True),
        sa.Column("output_column_count", sa.Integer(), nullable=True),
        sa.Column("output_file_size", sa.BigInteger(), nullable=True),
        sa.Column("output_checksum_sha256", sa.String(length=64), nullable=True),
        sa.Column("output_storage_key", sa.String(length=512), nullable=True),
        sa.Column("output_schema_metadata", sa.JSON(), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=False),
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
            ["created_by"],
            ["users.id"],
            name=op.f("fk_dataset_cleaning_runs_created_by_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id", "dataset_id", "source_version_id"],
            [
                "dataset_versions.workspace_id",
                "dataset_versions.project_id",
                "dataset_versions.dataset_id",
                "dataset_versions.id",
            ],
            name="fk_cleaning_runs_tenant_version",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dataset_cleaning_runs")),
        sa.UniqueConstraint(
            "output_storage_key",
            name=op.f("uq_dataset_cleaning_runs_output_storage_key"),
        ),
    )
    op.create_index(
        "ix_cleaning_runs_active_version_config_unique",
        "dataset_cleaning_runs",
        ["source_version_id", "config_hash"],
        unique=True,
        postgresql_where=sa.text("status IN ('PENDING', 'PROCESSING')"),
        sqlite_where=sa.text("status IN ('PENDING', 'PROCESSING')"),
    )
    op.create_index(
        "ix_cleaning_runs_dataset_status_created",
        "dataset_cleaning_runs",
        ["dataset_id", "status", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_cleaning_runs_version_created",
        "dataset_cleaning_runs",
        ["source_version_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_cleaning_runs_version_idempotency_unique",
        "dataset_cleaning_runs",
        ["source_version_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
        sqlite_where=sa.text("idempotency_key IS NOT NULL"),
    )
    op.create_index(
        op.f("ix_dataset_cleaning_runs_config_hash"),
        "dataset_cleaning_runs",
        ["config_hash"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_cleaning_runs_created_by"),
        "dataset_cleaning_runs",
        ["created_by"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_cleaning_runs_dataset_id"),
        "dataset_cleaning_runs",
        ["dataset_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_cleaning_runs_project_id"),
        "dataset_cleaning_runs",
        ["project_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_cleaning_runs_source_version_id"),
        "dataset_cleaning_runs",
        ["source_version_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_cleaning_runs_workspace_id"),
        "dataset_cleaning_runs",
        ["workspace_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop dataset_cleaning_runs and dataset_profiles tables."""
    op.drop_index(op.f("ix_dataset_cleaning_runs_workspace_id"), table_name="dataset_cleaning_runs")
    op.drop_index(
        op.f("ix_dataset_cleaning_runs_source_version_id"),
        table_name="dataset_cleaning_runs",
    )
    op.drop_index(op.f("ix_dataset_cleaning_runs_project_id"), table_name="dataset_cleaning_runs")
    op.drop_index(op.f("ix_dataset_cleaning_runs_dataset_id"), table_name="dataset_cleaning_runs")
    op.drop_index(op.f("ix_dataset_cleaning_runs_created_by"), table_name="dataset_cleaning_runs")
    op.drop_index(op.f("ix_dataset_cleaning_runs_config_hash"), table_name="dataset_cleaning_runs")
    op.drop_index("ix_cleaning_runs_version_idempotency_unique", table_name="dataset_cleaning_runs")
    op.drop_index("ix_cleaning_runs_version_created", table_name="dataset_cleaning_runs")
    op.drop_index("ix_cleaning_runs_dataset_status_created", table_name="dataset_cleaning_runs")
    op.drop_index(
        "ix_cleaning_runs_active_version_config_unique",
        table_name="dataset_cleaning_runs",
    )
    op.drop_table("dataset_cleaning_runs")

    op.drop_index(op.f("ix_dataset_profiles_workspace_id"), table_name="dataset_profiles")
    op.drop_index("ix_dataset_profiles_project_version_status", table_name="dataset_profiles")
    op.drop_index(op.f("ix_dataset_profiles_project_id"), table_name="dataset_profiles")
    op.drop_index(op.f("ix_dataset_profiles_dataset_version_id"), table_name="dataset_profiles")
    op.drop_index(op.f("ix_dataset_profiles_dataset_id"), table_name="dataset_profiles")
    op.drop_index(op.f("ix_dataset_profiles_created_by"), table_name="dataset_profiles")
    op.drop_table("dataset_profiles")
