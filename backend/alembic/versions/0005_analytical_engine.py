"""Add dataset_analyses table and cleaning-run tenant composite constraint.

Revision ID: 0005_analytical_engine
Revises: 0004_profiling_quality_cleaning
Create Date: 2026-12-20 19:25:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "0005_analytical_engine"
down_revision = "0004_profiling_quality_cleaning"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add composite tenant uniqueness on dataset_cleaning_runs and create dataset_analyses."""
    with op.batch_alter_table("dataset_cleaning_runs") as batch_op:
        batch_op.create_unique_constraint(
            "uq_cleaning_runs_tenant_ids",
            ["workspace_id", "project_id", "dataset_id", "source_version_id", "id"],
        )

    op.create_table(
        "dataset_analyses",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("dataset_id", sa.Uuid(), nullable=False),
        sa.Column("source_version_id", sa.Uuid(), nullable=False),
        sa.Column("source_cleaning_run_id", sa.Uuid(), nullable=True),
        sa.Column(
            "analysis_type",
            sa.Enum(
                "auto_discovery",
                "numeric_summary",
                "categorical_summary",
                "grouped_aggregation",
                "time_trend",
                "correlation",
                "distribution",
                "outlier_analysis",
                "relationship_discovery",
                name="analysistype",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column("analysis_name", sa.String(length=200), nullable=False),
        sa.Column("analysis_config", sa.JSON(), nullable=False),
        sa.Column("config_hash", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("source_checksum_sha256", sa.String(length=64), nullable=False),
        sa.Column("engine_name", sa.String(length=64), nullable=False),
        sa.Column("engine_version", sa.String(length=32), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "PENDING",
                "PROCESSING",
                "COMPLETED",
                "FAILED",
                name="analysisstatus",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("result_metadata", sa.JSON(), nullable=True),
        sa.Column("result_payload", sa.JSON(), nullable=True),
        sa.Column("result_storage_key", sa.String(length=512), nullable=True),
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
            name=op.f("fk_dataset_analyses_created_by_users"),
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
            name="fk_dataset_analyses_tenant_version",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            [
                "workspace_id",
                "project_id",
                "dataset_id",
                "source_version_id",
                "source_cleaning_run_id",
            ],
            [
                "dataset_cleaning_runs.workspace_id",
                "dataset_cleaning_runs.project_id",
                "dataset_cleaning_runs.dataset_id",
                "dataset_cleaning_runs.source_version_id",
                "dataset_cleaning_runs.id",
            ],
            name="fk_dataset_analyses_tenant_cleaning_run",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dataset_analyses")),
        sa.UniqueConstraint(
            "result_storage_key",
            name=op.f("uq_dataset_analyses_result_storage_key"),
        ),
    )

    op.create_index(
        "ix_dataset_analyses_active_config_unique",
        "dataset_analyses",
        ["source_version_id", "config_hash"],
        unique=True,
        postgresql_where=sa.text("status IN ('PENDING', 'PROCESSING')"),
        sqlite_where=sa.text("status IN ('PENDING', 'PROCESSING')"),
    )
    op.create_index(
        "ix_dataset_analyses_dataset_idempotency_unique",
        "dataset_analyses",
        ["dataset_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
        sqlite_where=sa.text("idempotency_key IS NOT NULL"),
    )
    op.create_index(
        "ix_dataset_analyses_dataset_status_created",
        "dataset_analyses",
        ["dataset_id", "status", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_dataset_analyses_version_run_type",
        "dataset_analyses",
        ["source_version_id", "source_cleaning_run_id", "analysis_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_analyses_analysis_type"),
        "dataset_analyses",
        ["analysis_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_analyses_config_hash"),
        "dataset_analyses",
        ["config_hash"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_analyses_created_by"),
        "dataset_analyses",
        ["created_by"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_analyses_dataset_id"),
        "dataset_analyses",
        ["dataset_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_analyses_project_id"),
        "dataset_analyses",
        ["project_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_analyses_source_checksum_sha256"),
        "dataset_analyses",
        ["source_checksum_sha256"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_analyses_source_cleaning_run_id"),
        "dataset_analyses",
        ["source_cleaning_run_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_analyses_source_version_id"),
        "dataset_analyses",
        ["source_version_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_analyses_workspace_id"),
        "dataset_analyses",
        ["workspace_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop dataset_analyses table and uq_cleaning_runs_tenant_ids constraint."""
    op.drop_index(op.f("ix_dataset_analyses_workspace_id"), table_name="dataset_analyses")
    op.drop_index(op.f("ix_dataset_analyses_source_version_id"), table_name="dataset_analyses")
    op.drop_index(op.f("ix_dataset_analyses_source_cleaning_run_id"), table_name="dataset_analyses")
    op.drop_index(op.f("ix_dataset_analyses_source_checksum_sha256"), table_name="dataset_analyses")
    op.drop_index(op.f("ix_dataset_analyses_project_id"), table_name="dataset_analyses")
    op.drop_index(op.f("ix_dataset_analyses_dataset_id"), table_name="dataset_analyses")
    op.drop_index(op.f("ix_dataset_analyses_created_by"), table_name="dataset_analyses")
    op.drop_index(op.f("ix_dataset_analyses_config_hash"), table_name="dataset_analyses")
    op.drop_index(op.f("ix_dataset_analyses_analysis_type"), table_name="dataset_analyses")
    op.drop_index("ix_dataset_analyses_version_run_type", table_name="dataset_analyses")
    op.drop_index("ix_dataset_analyses_dataset_status_created", table_name="dataset_analyses")
    op.drop_index("ix_dataset_analyses_dataset_idempotency_unique", table_name="dataset_analyses")
    op.drop_index("ix_dataset_analyses_active_config_unique", table_name="dataset_analyses")
    op.drop_table("dataset_analyses")

    with op.batch_alter_table("dataset_cleaning_runs") as batch_op:
        batch_op.drop_constraint("uq_cleaning_runs_tenant_ids", type_="unique")
