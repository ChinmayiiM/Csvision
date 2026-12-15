"""Add Phase 9 export_jobs, dashboard_shares, report_audit_events & revision snapshot titles.

Revision ID: 0008_reports_exports_and_sharing
Revises: 0007_dataset_lifecycle
Create Date: 2026-12-20 23:20:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "0008_reports_exports_and_sharing"
down_revision = "0007_dataset_lifecycle"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Extend dashboard_revisions and create export_jobs, dashboard_shares, report_audit_events."""
    with op.batch_alter_table("dashboard_revisions") as batch_op:
        batch_op.add_column(sa.Column("dashboard_name", sa.String(length=150), nullable=True))
        batch_op.add_column(sa.Column("dashboard_description", sa.Text(), nullable=True))
        batch_op.create_unique_constraint(
            "uq_dashboard_revisions_tenant_ids",
            ["workspace_id", "project_id", "dashboard_id", "id"],
        )

    op.execute(
        sa.text(
            "UPDATE dashboard_revisions "
            "SET dashboard_name = (SELECT name FROM dashboards WHERE dashboards.id = "
            "dashboard_revisions.dashboard_id), "
            "dashboard_description = (SELECT description FROM dashboards WHERE dashboards.id = "
            "dashboard_revisions.dashboard_id)"
        )
    )

    op.create_table(
        "export_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=False),
        sa.Column(
            "export_type",
            sa.Enum(
                "dataset_raw",
                "dataset_rows",
                "dataset_analytics",
                "dashboard",
                name="exportsourcetype",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("report_type", sa.String(length=64), nullable=True),
        sa.Column(
            "export_format",
            sa.Enum(
                "csv",
                "xlsx",
                "pdf",
                name="exportformat",
                native_enum=False,
                length=16,
            ),
            nullable=False,
        ),
        sa.Column("snapshot_mode", sa.String(length=16), nullable=True),
        sa.Column("dataset_id", sa.Uuid(), nullable=True),
        sa.Column("dataset_version_id", sa.Uuid(), nullable=True),
        sa.Column("cleaning_run_id", sa.Uuid(), nullable=True),
        sa.Column("dashboard_id", sa.Uuid(), nullable=True),
        sa.Column("dashboard_revision_id", sa.Uuid(), nullable=True),
        sa.Column("draft_version_number", sa.Integer(), nullable=True),
        sa.Column("source_checksum_sha256", sa.String(length=64), nullable=True),
        sa.Column("config_hash", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("report_title", sa.String(length=200), nullable=True),
        sa.Column("request_config", sa.JSON(), nullable=False),
        sa.Column("lineage_metadata", sa.JSON(), nullable=False),
        sa.Column(
            "execution_mode", sa.String(length=32), nullable=False, server_default="synchronous"
        ),
        sa.Column(
            "status",
            sa.Enum(
                "PENDING",
                "PROCESSING",
                "COMPLETED",
                "FAILED",
                "EXPIRED",
                "CANCELLED",
                name="exportjobstatus",
                native_enum=False,
                length=24,
            ),
            nullable=False,
            server_default="PENDING",
        ),
        sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("output_filename", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=128), nullable=False),
        sa.Column("artifact_storage_key", sa.String(length=512), nullable=True),
        sa.Column("artifact_size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("artifact_checksum_sha256", sa.String(length=64), nullable=True),
        sa.Column("row_count", sa.BigInteger(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_export_jobs")),
        sa.UniqueConstraint(
            "artifact_storage_key", name=op.f("uq_export_jobs_artifact_storage_key")
        ),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            ondelete="RESTRICT",
            name="fk_export_jobs_workspace_project",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id", "dataset_id"],
            ["datasets.workspace_id", "datasets.project_id", "datasets.id"],
            ondelete="RESTRICT",
            name="fk_export_jobs_tenant_dataset",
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
            name="fk_export_jobs_tenant_dataset_version",
        ),
        sa.ForeignKeyConstraint(
            [
                "workspace_id",
                "project_id",
                "dataset_id",
                "dataset_version_id",
                "cleaning_run_id",
            ],
            [
                "dataset_cleaning_runs.workspace_id",
                "dataset_cleaning_runs.project_id",
                "dataset_cleaning_runs.dataset_id",
                "dataset_cleaning_runs.source_version_id",
                "dataset_cleaning_runs.id",
            ],
            ondelete="RESTRICT",
            name="fk_export_jobs_tenant_cleaning_run",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id", "dashboard_id"],
            ["dashboards.workspace_id", "dashboards.project_id", "dashboards.id"],
            ondelete="RESTRICT",
            name="fk_export_jobs_tenant_dashboard",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id", "dashboard_id", "dashboard_revision_id"],
            [
                "dashboard_revisions.workspace_id",
                "dashboard_revisions.project_id",
                "dashboard_revisions.dashboard_id",
                "dashboard_revisions.id",
            ],
            ondelete="RESTRICT",
            name="fk_export_jobs_tenant_dashboard_revision",
        ),
    )
    op.create_index("ix_export_jobs_workspace_id", "export_jobs", ["workspace_id"])
    op.create_index("ix_export_jobs_project_id", "export_jobs", ["project_id"])
    op.create_index("ix_export_jobs_requested_by", "export_jobs", ["requested_by"])
    op.create_index("ix_export_jobs_export_type", "export_jobs", ["export_type"])
    op.create_index("ix_export_jobs_dataset_id", "export_jobs", ["dataset_id"])
    op.create_index("ix_export_jobs_dataset_version_id", "export_jobs", ["dataset_version_id"])
    op.create_index("ix_export_jobs_cleaning_run_id", "export_jobs", ["cleaning_run_id"])
    op.create_index("ix_export_jobs_dashboard_id", "export_jobs", ["dashboard_id"])
    op.create_index(
        "ix_export_jobs_dashboard_revision_id", "export_jobs", ["dashboard_revision_id"]
    )
    op.create_index("ix_export_jobs_config_hash", "export_jobs", ["config_hash"])
    op.create_index("ix_export_jobs_status", "export_jobs", ["status"])
    op.create_index(
        "ix_export_jobs_project_status_created",
        "export_jobs",
        ["project_id", "status", "created_at"],
    )
    op.create_index("ix_export_jobs_expires_at", "export_jobs", ["status", "expires_at"])
    op.create_index(
        "ix_export_jobs_actor_idempotency_unique",
        "export_jobs",
        ["project_id", "requested_by", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text(
            "idempotency_key IS NOT NULL AND status IN ('PENDING', 'PROCESSING', 'COMPLETED')"
        ),
        sqlite_where=sa.text(
            "idempotency_key IS NOT NULL AND status IN ('PENDING', 'PROCESSING', 'COMPLETED')"
        ),
    )

    op.create_table(
        "dashboard_shares",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("dashboard_id", sa.Uuid(), nullable=False),
        sa.Column("published_revision_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "ACTIVE",
                "REVOKED",
                "EXPIRED",
                name="dashboardsharestatus",
                native_enum=False,
                length=24,
            ),
            nullable=False,
            server_default="ACTIVE",
        ),
        sa.Column("label", sa.String(length=150), nullable=True),
        sa.Column("allow_exports", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("max_accesses", sa.Integer(), nullable=True),
        sa.Column("access_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_accessed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by", sa.Uuid(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("metadata", sa.JSON(), nullable=False),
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dashboard_shares")),
        sa.UniqueConstraint("token_hash", name="uq_dashboard_shares_token_hash"),
        sa.ForeignKeyConstraint(["revoked_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id", "dashboard_id"],
            ["dashboards.workspace_id", "dashboards.project_id", "dashboards.id"],
            ondelete="RESTRICT",
            name="fk_dashboard_shares_tenant_dashboard",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id", "dashboard_id", "published_revision_id"],
            [
                "dashboard_revisions.workspace_id",
                "dashboard_revisions.project_id",
                "dashboard_revisions.dashboard_id",
                "dashboard_revisions.id",
            ],
            ondelete="RESTRICT",
            name="fk_dashboard_shares_tenant_revision",
        ),
    )
    op.create_index("ix_dashboard_shares_workspace_id", "dashboard_shares", ["workspace_id"])
    op.create_index("ix_dashboard_shares_project_id", "dashboard_shares", ["project_id"])
    op.create_index("ix_dashboard_shares_dashboard_id", "dashboard_shares", ["dashboard_id"])
    op.create_index(
        "ix_dashboard_shares_published_revision_id",
        "dashboard_shares",
        ["published_revision_id"],
    )
    op.create_index("ix_dashboard_shares_status", "dashboard_shares", ["status"])
    op.create_index("ix_dashboard_shares_created_by", "dashboard_shares", ["created_by"])
    op.create_index(
        "ix_dashboard_shares_dashboard_status_created",
        "dashboard_shares",
        ["dashboard_id", "status", "created_at"],
    )

    op.create_table(
        "report_audit_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column(
            "event_type",
            sa.Enum(
                "DATASET_EXPORT_REQUESTED",
                "DATASET_EXPORT_COMPLETED",
                "DATASET_EXPORT_FAILED",
                "DASHBOARD_EXPORT_REQUESTED",
                "DASHBOARD_EXPORT_COMPLETED",
                "DASHBOARD_EXPORT_FAILED",
                "EXPORT_ARTIFACT_DOWNLOADED",
                "EXPORT_JOB_CANCELLED",
                "EXPORT_ARTIFACT_EXPIRED",
                "SHARE_CREATED",
                "SHARE_ACCESSED",
                "SHARE_REVOKED",
                "SHARE_EXPIRED",
                "SHARE_ACCESS_DENIED",
                name="reportauditeventtype",
                native_enum=False,
                length=48,
            ),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="success"),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("share_id", sa.Uuid(), nullable=True),
        sa.Column("export_job_id", sa.Uuid(), nullable=True),
        sa.Column("dashboard_id", sa.Uuid(), nullable=True),
        sa.Column("dataset_id", sa.Uuid(), nullable=True),
        sa.Column("dataset_version_id", sa.Uuid(), nullable=True),
        sa.Column("dashboard_revision_id", sa.Uuid(), nullable=True),
        sa.Column("details", sa.JSON(), nullable=False),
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
        sa.PrimaryKeyConstraint("id", name=op.f("pk_report_audit_events")),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            ondelete="RESTRICT",
            name="fk_report_audit_workspace_project",
        ),
    )
    op.create_index("ix_report_audit_events_workspace_id", "report_audit_events", ["workspace_id"])
    op.create_index("ix_report_audit_events_project_id", "report_audit_events", ["project_id"])
    op.create_index("ix_report_audit_events_event_type", "report_audit_events", ["event_type"])
    op.create_index("ix_report_audit_events_actor_id", "report_audit_events", ["actor_id"])
    op.create_index(
        "ix_report_audit_project_type_created",
        "report_audit_events",
        ["project_id", "event_type", "created_at"],
    )
    op.create_index(
        "ix_report_audit_export_job", "report_audit_events", ["export_job_id", "created_at"]
    )
    op.create_index("ix_report_audit_share_id", "report_audit_events", ["share_id", "created_at"])


def downgrade() -> None:
    """Reverse Phase 9 reporting, export job, dashboard sharing, and audit schema changes."""
    op.drop_index("ix_report_audit_share_id", table_name="report_audit_events")
    op.drop_index("ix_report_audit_export_job", table_name="report_audit_events")
    op.drop_index("ix_report_audit_project_type_created", table_name="report_audit_events")
    op.drop_index("ix_report_audit_events_actor_id", table_name="report_audit_events")
    op.drop_index("ix_report_audit_events_event_type", table_name="report_audit_events")
    op.drop_index("ix_report_audit_events_project_id", table_name="report_audit_events")
    op.drop_index("ix_report_audit_events_workspace_id", table_name="report_audit_events")
    op.drop_table("report_audit_events")

    op.drop_index("ix_dashboard_shares_dashboard_status_created", table_name="dashboard_shares")
    op.drop_index("ix_dashboard_shares_created_by", table_name="dashboard_shares")
    op.drop_index("ix_dashboard_shares_status", table_name="dashboard_shares")
    op.drop_index("ix_dashboard_shares_published_revision_id", table_name="dashboard_shares")
    op.drop_index("ix_dashboard_shares_dashboard_id", table_name="dashboard_shares")
    op.drop_index("ix_dashboard_shares_project_id", table_name="dashboard_shares")
    op.drop_index("ix_dashboard_shares_workspace_id", table_name="dashboard_shares")
    op.drop_table("dashboard_shares")

    op.drop_index("ix_export_jobs_actor_idempotency_unique", table_name="export_jobs")
    op.drop_index("ix_export_jobs_expires_at", table_name="export_jobs")
    op.drop_index("ix_export_jobs_project_status_created", table_name="export_jobs")
    op.drop_index("ix_export_jobs_status", table_name="export_jobs")
    op.drop_index("ix_export_jobs_config_hash", table_name="export_jobs")
    op.drop_index("ix_export_jobs_dashboard_revision_id", table_name="export_jobs")
    op.drop_index("ix_export_jobs_dashboard_id", table_name="export_jobs")
    op.drop_index("ix_export_jobs_cleaning_run_id", table_name="export_jobs")
    op.drop_index("ix_export_jobs_dataset_version_id", table_name="export_jobs")
    op.drop_index("ix_export_jobs_dataset_id", table_name="export_jobs")
    op.drop_index("ix_export_jobs_export_type", table_name="export_jobs")
    op.drop_index("ix_export_jobs_requested_by", table_name="export_jobs")
    op.drop_index("ix_export_jobs_project_id", table_name="export_jobs")
    op.drop_index("ix_export_jobs_workspace_id", table_name="export_jobs")
    op.drop_table("export_jobs")

    with op.batch_alter_table("dashboard_revisions") as batch_op:
        batch_op.drop_constraint("uq_dashboard_revisions_tenant_ids", type_="unique")
        batch_op.drop_column("dashboard_description")
        batch_op.drop_column("dashboard_name")
