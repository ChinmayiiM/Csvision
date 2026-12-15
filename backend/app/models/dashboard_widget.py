"""DashboardWidget ORM model enforcing composite tenant and dataset lineage FKs."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    Boolean,
    Enum,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import ChartType, WidgetType

if TYPE_CHECKING:
    from app.models.dashboard import Dashboard


def _widget_type_values(enum_cls: type[WidgetType]) -> list[str]:
    return [member.value for member in enum_cls]


def _chart_type_values(enum_cls: type[ChartType]) -> list[str]:
    return [member.value for member in enum_cls]


class DashboardWidget(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Single validated analytical or descriptive widget pinned to a dashboard."""

    __tablename__ = "dashboard_widgets"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "project_id", "dashboard_id"],
            ["dashboards.workspace_id", "dashboards.project_id", "dashboards.id"],
            ondelete="RESTRICT",
            name="fk_dashboard_widgets_tenant_dashboard",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "project_id", "dataset_id"],
            ["datasets.workspace_id", "datasets.project_id", "datasets.id"],
            ondelete="RESTRICT",
            name="fk_dashboard_widgets_tenant_dataset",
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
            name="fk_dashboard_widgets_tenant_version",
        ),
        ForeignKeyConstraint(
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
            name="fk_dashboard_widgets_tenant_cleaning_run",
        ),
        Index(
            "ix_dashboard_widgets_dashboard_order",
            "dashboard_id",
            "display_order",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    dashboard_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    dataset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True, index=True
    )
    dataset_version_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True, index=True
    )
    cleaning_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True, index=True
    )
    expected_source_checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)

    title: Mapped[str] = mapped_column(String(150), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    widget_type: Mapped[WidgetType] = mapped_column(
        Enum(
            WidgetType,
            values_callable=_widget_type_values,
            native_enum=False,
            length=32,
            validate_strings=True,
        ),
        nullable=False,
        index=True,
    )
    chart_type: Mapped[ChartType | None] = mapped_column(
        Enum(
            ChartType,
            values_callable=_chart_type_values,
            native_enum=False,
            length=32,
            validate_strings=True,
        ),
        nullable=True,
    )
    position_x: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    position_y: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    width: Mapped[int] = mapped_column(Integer, nullable=False, default=6)
    height: Mapped[int] = mapped_column(Integer, nullable=False, default=4)
    display_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    configuration: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    data_source_config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    display_options: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    is_visible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    dashboard: Mapped[Dashboard] = relationship(
        "Dashboard",
        back_populates="widgets",
        foreign_keys=[workspace_id, project_id, dashboard_id],
        overlaps="widgets",
    )

    @validates("title")
    def _validate_title(self, _key: str, value: str) -> str:
        return " ".join(value.strip().split())
