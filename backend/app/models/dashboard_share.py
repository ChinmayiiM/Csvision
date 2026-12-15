"""DashboardShare ORM model enforcing capability-based, revision-pinned sharing."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import DashboardShareStatus

if TYPE_CHECKING:
    from app.models.dashboard import Dashboard
    from app.models.dashboard_revision import DashboardRevision
    from app.models.user import User


def _status_values(enum_cls: type[DashboardShareStatus]) -> list[str]:
    return [member.value for member in enum_cls]


class DashboardShare(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Revocable, expiring, published-revision-pinned dashboard share capability."""

    __tablename__ = "dashboard_shares"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "project_id", "dashboard_id"],
            ["dashboards.workspace_id", "dashboards.project_id", "dashboards.id"],
            ondelete="RESTRICT",
            name="fk_dashboard_shares_tenant_dashboard",
        ),
        ForeignKeyConstraint(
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
        UniqueConstraint("token_hash", name="uq_dashboard_shares_token_hash"),
        Index(
            "ix_dashboard_shares_dashboard_status_created",
            "dashboard_id",
            "status",
            "created_at",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    dashboard_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    published_revision_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), nullable=False, index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[DashboardShareStatus] = mapped_column(
        Enum(
            DashboardShareStatus,
            values_callable=_status_values,
            native_enum=False,
            length=24,
            validate_strings=True,
        ),
        nullable=False,
        default=DashboardShareStatus.ACTIVE,
        index=True,
    )
    label: Mapped[str | None] = mapped_column(String(150), nullable=True)
    allow_exports: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    max_accesses: Mapped[int | None] = mapped_column(Integer, nullable=True)
    access_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_accessed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSON, nullable=False, default=dict
    )

    dashboard: Mapped[Dashboard] = relationship(
        "Dashboard",
        foreign_keys=[workspace_id, project_id, dashboard_id],
        overlaps="published_revision",
    )
    published_revision: Mapped[DashboardRevision] = relationship(
        "DashboardRevision",
        foreign_keys=[workspace_id, project_id, dashboard_id, published_revision_id],
        overlaps="dashboard",
    )
    creator: Mapped[User] = relationship("User", foreign_keys=[created_by])
    revoker: Mapped[User | None] = relationship("User", foreign_keys=[revoked_by])
