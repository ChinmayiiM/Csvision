"""Add dashboards, dashboard_widgets, and dashboard_revisions tables.

Revision ID: 0006_dashboards_engine
Revises: 0005_analytical_engine
Create Date: 2026-12-20 20:58:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "0006_dashboards_engine"
down_revision = "0005_analytical_engine"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create dashboards, dashboard_revisions, and dashboard_widgets tables."""
    op.create_table(
        "dashboards",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("name_normalized", sa.String(length=150), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "DRAFT",
                "PUBLISHED",
                "ARCHIVED",
                name="dashboardstatus",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("visibility", sa.String(length=32), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("layout_config", sa.JSON(), nullable=False),
        sa.Column("theme_config", sa.JSON(), nullable=False),
        sa.Column("default_filters", sa.JSON(), nullable=False),
        sa.Column("metadata", sa.JSON(), nullable=False),
        sa.Column("published_revision_id", sa.Uuid(), nullable=True),
        sa.Column("published_revision_number", sa.Integer(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("updated_by", sa.Uuid(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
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
            name=op.f("fk_dashboards_created_by_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_dashboards_updated_by_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            name="fk_dashboards_workspace_project",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dashboards")),
        sa.UniqueConstraint("workspace_id", "project_id", "id", name="uq_dashboards_tenant_ids"),
    )
    op.create_index(op.f("ix_dashboards_created_by"), "dashboards", ["created_by"], unique=False)
    op.create_index(
        op.f("ix_dashboards_name_normalized"), "dashboards", ["name_normalized"], unique=False
    )
    op.create_index(
        "ix_dashboards_project_active_name_unique",
        "dashboards",
        ["project_id", "name_normalized"],
        unique=True,
        postgresql_where=sa.text("status != 'ARCHIVED'"),
        sqlite_where=sa.text("status != 'ARCHIVED'"),
    )
    op.create_index(op.f("ix_dashboards_project_id"), "dashboards", ["project_id"], unique=False)
    op.create_index(
        "ix_dashboards_project_status_updated",
        "dashboards",
        ["project_id", "status", "updated_at"],
        unique=False,
    )
    op.create_index(op.f("ix_dashboards_status"), "dashboards", ["status"], unique=False)
    op.create_index(op.f("ix_dashboards_updated_by"), "dashboards", ["updated_by"], unique=False)
    op.create_index(
        op.f("ix_dashboards_workspace_id"), "dashboards", ["workspace_id"], unique=False
    )

    op.create_table(
        "dashboard_revisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("dashboard_id", sa.Uuid(), nullable=False),
        sa.Column("revision_number", sa.Integer(), nullable=False),
        sa.Column("change_summary", sa.String(length=255), nullable=False),
        sa.Column("is_published_snapshot", sa.Boolean(), nullable=False),
        sa.Column("layout_config", sa.JSON(), nullable=False),
        sa.Column("theme_config", sa.JSON(), nullable=False),
        sa.Column("default_filters", sa.JSON(), nullable=False),
        sa.Column("widgets_snapshot", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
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
            name=op.f("fk_dashboard_revisions_created_by_users"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id", "dashboard_id"],
            ["dashboards.workspace_id", "dashboards.project_id", "dashboards.id"],
            name="fk_dashboard_revisions_tenant_dashboard",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dashboard_revisions")),
        sa.UniqueConstraint(
            "dashboard_id", "revision_number", name="uq_dashboard_revisions_number"
        ),
    )
    op.create_index(
        op.f("ix_dashboard_revisions_created_by"),
        "dashboard_revisions",
        ["created_by"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dashboard_revisions_dashboard_id"),
        "dashboard_revisions",
        ["dashboard_id"],
        unique=False,
    )
    op.create_index(
        "ix_dashboard_revisions_dashboard_published",
        "dashboard_revisions",
        ["dashboard_id", "is_published_snapshot", "revision_number"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dashboard_revisions_project_id"),
        "dashboard_revisions",
        ["project_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dashboard_revisions_workspace_id"),
        "dashboard_revisions",
        ["workspace_id"],
        unique=False,
    )

    op.create_table(
        "dashboard_widgets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("dashboard_id", sa.Uuid(), nullable=False),
        sa.Column("dataset_id", sa.Uuid(), nullable=True),
        sa.Column("dataset_version_id", sa.Uuid(), nullable=True),
        sa.Column("cleaning_run_id", sa.Uuid(), nullable=True),
        sa.Column("expected_source_checksum", sa.String(length=64), nullable=True),
        sa.Column("title", sa.String(length=150), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "widget_type",
            sa.Enum(
                "kpi",
                "table",
                "chart",
                "quality",
                "text",
                name="widgettype",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "chart_type",
            sa.Enum(
                "bar",
                "line",
                "area",
                "pie",
                "donut",
                "histogram",
                "scatter",
                "heatmap",
                name="charttype",
                native_enum=False,
                length=32,
            ),
            nullable=True,
        ),
        sa.Column("position_x", sa.Integer(), nullable=False),
        sa.Column("position_y", sa.Integer(), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("display_order", sa.Integer(), nullable=False),
        sa.Column("configuration", sa.JSON(), nullable=False),
        sa.Column("data_source_config", sa.JSON(), nullable=False),
        sa.Column("display_options", sa.JSON(), nullable=False),
        sa.Column("is_visible", sa.Boolean(), nullable=False),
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
            ["workspace_id", "project_id", "dashboard_id"],
            ["dashboards.workspace_id", "dashboards.project_id", "dashboards.id"],
            name="fk_dashboard_widgets_tenant_dashboard",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "project_id", "dataset_id"],
            ["datasets.workspace_id", "datasets.project_id", "datasets.id"],
            name="fk_dashboard_widgets_tenant_dataset",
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
            name="fk_dashboard_widgets_tenant_version",
            ondelete="RESTRICT",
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
            name="fk_dashboard_widgets_tenant_cleaning_run",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dashboard_widgets")),
    )
    op.create_index(
        op.f("ix_dashboard_widgets_cleaning_run_id"),
        "dashboard_widgets",
        ["cleaning_run_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dashboard_widgets_dashboard_id"),
        "dashboard_widgets",
        ["dashboard_id"],
        unique=False,
    )
    op.create_index(
        "ix_dashboard_widgets_dashboard_order",
        "dashboard_widgets",
        ["dashboard_id", "display_order"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dashboard_widgets_dataset_id"),
        "dashboard_widgets",
        ["dataset_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dashboard_widgets_dataset_version_id"),
        "dashboard_widgets",
        ["dataset_version_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dashboard_widgets_project_id"),
        "dashboard_widgets",
        ["project_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dashboard_widgets_widget_type"),
        "dashboard_widgets",
        ["widget_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_dashboard_widgets_workspace_id"),
        "dashboard_widgets",
        ["workspace_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop dashboard_widgets, dashboard_revisions, and dashboards tables."""
    op.drop_index(op.f("ix_dashboard_widgets_workspace_id"), table_name="dashboard_widgets")
    op.drop_index(op.f("ix_dashboard_widgets_widget_type"), table_name="dashboard_widgets")
    op.drop_index(op.f("ix_dashboard_widgets_project_id"), table_name="dashboard_widgets")
    op.drop_index(op.f("ix_dashboard_widgets_dataset_version_id"), table_name="dashboard_widgets")
    op.drop_index(op.f("ix_dashboard_widgets_dataset_id"), table_name="dashboard_widgets")
    op.drop_index("ix_dashboard_widgets_dashboard_order", table_name="dashboard_widgets")
    op.drop_index(op.f("ix_dashboard_widgets_dashboard_id"), table_name="dashboard_widgets")
    op.drop_index(op.f("ix_dashboard_widgets_cleaning_run_id"), table_name="dashboard_widgets")
    op.drop_table("dashboard_widgets")

    op.drop_index(op.f("ix_dashboard_revisions_workspace_id"), table_name="dashboard_revisions")
    op.drop_index(op.f("ix_dashboard_revisions_project_id"), table_name="dashboard_revisions")
    op.drop_index("ix_dashboard_revisions_dashboard_published", table_name="dashboard_revisions")
    op.drop_index(op.f("ix_dashboard_revisions_dashboard_id"), table_name="dashboard_revisions")
    op.drop_index(op.f("ix_dashboard_revisions_created_by"), table_name="dashboard_revisions")
    op.drop_table("dashboard_revisions")

    op.drop_index(op.f("ix_dashboards_workspace_id"), table_name="dashboards")
    op.drop_index(op.f("ix_dashboards_updated_by"), table_name="dashboards")
    op.drop_index(op.f("ix_dashboards_status"), table_name="dashboards")
    op.drop_index("ix_dashboards_project_status_updated", table_name="dashboards")
    op.drop_index(op.f("ix_dashboards_project_id"), table_name="dashboards")
    op.drop_index("ix_dashboards_project_active_name_unique", table_name="dashboards")
    op.drop_index(op.f("ix_dashboards_name_normalized"), table_name="dashboards")
    op.drop_index(op.f("ix_dashboards_created_by"), table_name="dashboards")
    op.drop_table("dashboards")
