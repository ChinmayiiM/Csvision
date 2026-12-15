"""Add dataset, dataset_version, and dataset_processing_job tables.

Revision ID: 0003_dataset_ingestion_domain
Revises: 0002_workspace_project_domain
Create Date: 2026-12-20 12:35:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "0003_dataset_ingestion_domain"
down_revision = "0002_workspace_project_domain"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create dataset, dataset version, and processing job tables."""
    op.create_table(
        "datasets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.Enum("active", "archived", name="datasetstatus", native_enum=False, length=32),
            nullable=False,
        ),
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
            name=op.f("fk_datasets_created_by_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            name="fk_datasets_workspace_project",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_datasets")),
        sa.UniqueConstraint("project_id", "name", name="uq_datasets_project_id_name"),
        sa.UniqueConstraint(
            "workspace_id",
            "project_id",
            "id",
            name="uq_datasets_workspace_project_id",
        ),
    )
    op.create_index(op.f("ix_datasets_created_by"), "datasets", ["created_by"], unique=False)
    op.create_index(op.f("ix_datasets_project_id"), "datasets", ["project_id"], unique=False)
    op.create_index(op.f("ix_datasets_status"), "datasets", ["status"], unique=False)
    op.create_index(op.f("ix_datasets_workspace_id"), "datasets", ["workspace_id"], unique=False)
    op.create_index(
        "ix_datasets_workspace_project_status_created",
        "datasets",
        ["workspace_id", "project_id", "status", "created_at"],
        unique=False,
    )

    op.create_table(
        "dataset_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("dataset_id", sa.Uuid(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("raw_storage_key", sa.String(length=512), nullable=False),
        sa.Column("analytical_storage_key", sa.String(length=512), nullable=True),
        sa.Column("file_size", sa.BigInteger(), nullable=False),
        sa.Column("checksum_sha256", sa.String(length=64), nullable=False),
        sa.Column("detected_encoding", sa.String(length=32), nullable=False),
        sa.Column("detected_delimiter", sa.String(length=8), nullable=False),
        sa.Column("has_header", sa.Boolean(), nullable=False),
        sa.Column("row_count", sa.BigInteger(), nullable=True),
        sa.Column("column_count", sa.Integer(), nullable=True),
        sa.Column("schema_metadata", sa.JSON(), nullable=True),
        sa.Column("warnings_metadata", sa.JSON(), nullable=True),
        sa.Column(
            "processing_status",
            sa.Enum(
                "pending",
                "processing",
                "completed",
                "failed",
                name="versionprocessingstatus",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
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
            name=op.f("fk_dataset_versions_created_by_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id", "dataset_id"],
            ["datasets.workspace_id", "datasets.project_id", "datasets.id"],
            name="fk_dataset_versions_tenant_dataset",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dataset_versions")),
        sa.UniqueConstraint(
            "analytical_storage_key",
            name=op.f("uq_dataset_versions_analytical_storage_key"),
        ),
        sa.UniqueConstraint(
            "dataset_id",
            "version_number",
            name="uq_dataset_versions_dataset_id_version_number",
        ),
        sa.UniqueConstraint(
            "raw_storage_key",
            name=op.f("uq_dataset_versions_raw_storage_key"),
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "project_id",
            "dataset_id",
            "id",
            name="uq_dataset_versions_tenant_ids",
        ),
    )
    op.create_index(
        op.f("ix_dataset_versions_checksum_sha256"),
        "dataset_versions",
        ["checksum_sha256"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_versions_created_by"),
        "dataset_versions",
        ["created_by"],
        unique=False,
    )
    op.create_index(
        "ix_dataset_versions_dataset_checksum",
        "dataset_versions",
        ["dataset_id", "checksum_sha256"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_versions_dataset_id"),
        "dataset_versions",
        ["dataset_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_versions_project_id"),
        "dataset_versions",
        ["project_id"],
        unique=False,
    )
    op.create_index(
        "ix_dataset_versions_project_status",
        "dataset_versions",
        ["project_id", "processing_status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_versions_workspace_id"),
        "dataset_versions",
        ["workspace_id"],
        unique=False,
    )

    op.create_table(
        "dataset_processing_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("dataset_id", sa.Uuid(), nullable=True),
        sa.Column("dataset_version_id", sa.Uuid(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "PENDING",
                "UPLOADING",
                "PROCESSING",
                "COMPLETED",
                "FAILED",
                "CANCELLED",
                name="jobstatus",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("progress", sa.Integer(), nullable=False),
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
            name=op.f("fk_dataset_processing_jobs_created_by_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            name="fk_dataset_jobs_workspace_project",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id", "dataset_id"],
            ["datasets.workspace_id", "datasets.project_id", "datasets.id"],
            name="fk_dataset_jobs_tenant_dataset",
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
            name="fk_dataset_jobs_tenant_version",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dataset_processing_jobs")),
    )
    op.create_index(
        "ix_dataset_jobs_active_version_unique",
        "dataset_processing_jobs",
        ["dataset_version_id"],
        unique=True,
        postgresql_where=sa.text(
            "dataset_version_id IS NOT NULL AND status IN ('PENDING', 'UPLOADING', 'PROCESSING')"
        ),
        sqlite_where=sa.text(
            "dataset_version_id IS NOT NULL AND status IN ('PENDING', 'UPLOADING', 'PROCESSING')"
        ),
    )
    op.create_index(
        "ix_dataset_jobs_project_status_created",
        "dataset_processing_jobs",
        ["project_id", "status", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_dataset_jobs_version_status",
        "dataset_processing_jobs",
        ["dataset_version_id", "status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_processing_jobs_created_by"),
        "dataset_processing_jobs",
        ["created_by"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_processing_jobs_dataset_id"),
        "dataset_processing_jobs",
        ["dataset_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_processing_jobs_dataset_version_id"),
        "dataset_processing_jobs",
        ["dataset_version_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_processing_jobs_project_id"),
        "dataset_processing_jobs",
        ["project_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dataset_processing_jobs_workspace_id"),
        "dataset_processing_jobs",
        ["workspace_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop dataset processing jobs, dataset versions, and datasets tables."""
    op.drop_index(
        op.f("ix_dataset_processing_jobs_workspace_id"),
        table_name="dataset_processing_jobs",
    )
    op.drop_index(
        op.f("ix_dataset_processing_jobs_project_id"),
        table_name="dataset_processing_jobs",
    )
    op.drop_index(
        op.f("ix_dataset_processing_jobs_dataset_version_id"),
        table_name="dataset_processing_jobs",
    )
    op.drop_index(
        op.f("ix_dataset_processing_jobs_dataset_id"),
        table_name="dataset_processing_jobs",
    )
    op.drop_index(
        op.f("ix_dataset_processing_jobs_created_by"),
        table_name="dataset_processing_jobs",
    )
    op.drop_index("ix_dataset_jobs_version_status", table_name="dataset_processing_jobs")
    op.drop_index("ix_dataset_jobs_project_status_created", table_name="dataset_processing_jobs")
    op.drop_index("ix_dataset_jobs_active_version_unique", table_name="dataset_processing_jobs")
    op.drop_table("dataset_processing_jobs")

    op.drop_index(op.f("ix_dataset_versions_workspace_id"), table_name="dataset_versions")
    op.drop_index("ix_dataset_versions_project_status", table_name="dataset_versions")
    op.drop_index(op.f("ix_dataset_versions_project_id"), table_name="dataset_versions")
    op.drop_index(op.f("ix_dataset_versions_dataset_id"), table_name="dataset_versions")
    op.drop_index("ix_dataset_versions_dataset_checksum", table_name="dataset_versions")
    op.drop_index(op.f("ix_dataset_versions_created_by"), table_name="dataset_versions")
    op.drop_index(op.f("ix_dataset_versions_checksum_sha256"), table_name="dataset_versions")
    op.drop_table("dataset_versions")

    op.drop_index("ix_datasets_workspace_project_status_created", table_name="datasets")
    op.drop_index(op.f("ix_datasets_workspace_id"), table_name="datasets")
    op.drop_index(op.f("ix_datasets_status"), table_name="datasets")
    op.drop_index(op.f("ix_datasets_project_id"), table_name="datasets")
    op.drop_index(op.f("ix_datasets_created_by"), table_name="datasets")
    op.drop_table("datasets")
