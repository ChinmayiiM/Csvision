"""DashboardRevision ORM model storing immutable layout, filter, and widget snapshots."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.dashboard import Dashboard
    from app.models.user import User


class DashboardRevision(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Immutable snapshot created on dashboard generation, updates, and publication."""

    __tablename__ = "dashboard_revisions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "project_id", "dashboard_id"],
            ["dashboards.workspace_id", "dashboards.project_id", "dashboards.id"],
            ondelete="RESTRICT",
            name="fk_dashboard_revisions_tenant_dashboard",
        ),
        UniqueConstraint(
            "workspace_id",
            "project_id",
            "dashboard_id",
            "id",
            name="uq_dashboard_revisions_tenant_ids",
        ),
        UniqueConstraint(
            "dashboard_id",
            "revision_number",
            name="uq_dashboard_revisions_number",
        ),
        Index(
            "ix_dashboard_revisions_dashboard_published",
            "dashboard_id",
            "is_published_snapshot",
            "revision_number",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    dashboard_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    revision_number: Mapped[int] = mapped_column(Integer, nullable=False)
    change_summary: Mapped[str] = mapped_column(String(255), nullable=False)
    is_published_snapshot: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    dashboard_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    dashboard_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    layout_config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    theme_config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    default_filters: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    widgets_snapshot: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    dashboard: Mapped[Dashboard] = relationship(
        "Dashboard",
        back_populates="revisions",
        foreign_keys=[workspace_id, project_id, dashboard_id],
        overlaps="revisions",
    )
    creator: Mapped[User] = relationship("User", foreign_keys=[created_by])
