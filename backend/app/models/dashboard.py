"""Dashboard ORM model with project-scoped active-name uniqueness and concurrency control."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import DashboardStatus

if TYPE_CHECKING:
    from app.models.dashboard_revision import DashboardRevision
    from app.models.dashboard_widget import DashboardWidget
    from app.models.project import Project
    from app.models.user import User


def _status_values(enum_cls: type[DashboardStatus]) -> list[str]:
    return [member.value for member in enum_cls]


class Dashboard(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Project-scoped interactive dashboard container supporting draft & published snapshots."""

    __tablename__ = "dashboards"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            ondelete="RESTRICT",
            name="fk_dashboards_workspace_project",
        ),
        UniqueConstraint(
            "workspace_id",
            "project_id",
            "id",
            name="uq_dashboards_tenant_ids",
        ),
        Index(
            "ix_dashboards_project_active_name_unique",
            "project_id",
            "name_normalized",
            unique=True,
            postgresql_where=text("status != 'ARCHIVED'"),
            sqlite_where=text("status != 'ARCHIVED'"),
        ),
        Index(
            "ix_dashboards_project_status_updated",
            "project_id",
            "status",
            "updated_at",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    name_normalized: Mapped[str] = mapped_column(String(150), nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[DashboardStatus] = mapped_column(
        Enum(
            DashboardStatus,
            values_callable=_status_values,
            native_enum=False,
            length=32,
            validate_strings=True,
        ),
        nullable=False,
        default=DashboardStatus.DRAFT,
        index=True,
    )
    visibility: Mapped[str] = mapped_column(String(32), nullable=False, default="project_members")
    version_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    layout_config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    theme_config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    default_filters: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSON, nullable=False, default=dict
    )
    published_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True
    )
    published_revision_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_by: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    updated_by: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    project: Mapped[Project] = relationship(
        "Project",
        back_populates="dashboards",
        foreign_keys=[workspace_id, project_id],
    )
    creator: Mapped[User] = relationship("User", foreign_keys=[created_by])
    updater: Mapped[User] = relationship("User", foreign_keys=[updated_by])
    widgets: Mapped[list[DashboardWidget]] = relationship(
        "DashboardWidget",
        back_populates="dashboard",
        foreign_keys=(
            "[DashboardWidget.workspace_id, DashboardWidget.project_id, "
            "DashboardWidget.dashboard_id]"
        ),
        order_by="DashboardWidget.display_order",
        passive_deletes=True,
    )
    revisions: Mapped[list[DashboardRevision]] = relationship(
        "DashboardRevision",
        back_populates="dashboard",
        foreign_keys=(
            "[DashboardRevision.workspace_id, DashboardRevision.project_id, "
            "DashboardRevision.dashboard_id]"
        ),
        order_by="DashboardRevision.revision_number.desc()",
        passive_deletes=True,
    )

    @validates("name")
    def _validate_name(self, _key: str, value: str) -> str:
        cleaned = " ".join(value.strip().split())
        self.name_normalized = cleaned.lower()
        return cleaned
