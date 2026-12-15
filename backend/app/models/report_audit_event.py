"""Append-only ReportAuditEvent ORM model covering exports, downloads & sharing."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import JSON, Enum, ForeignKey, ForeignKeyConstraint, Index, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import ReportAuditEventType

if TYPE_CHECKING:
    from app.models.user import User


def _event_values(enum_cls: type[ReportAuditEventType]) -> list[str]:
    return [member.value for member in enum_cls]


class ReportAuditEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Immutable audit log recording report export and dashboard sharing operations."""

    __tablename__ = "report_audit_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            ondelete="RESTRICT",
            name="fk_report_audit_workspace_project",
        ),
        Index(
            "ix_report_audit_project_type_created",
            "project_id",
            "event_type",
            "created_at",
        ),
        Index(
            "ix_report_audit_export_job",
            "export_job_id",
            "created_at",
        ),
        Index(
            "ix_report_audit_share_id",
            "share_id",
            "created_at",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    event_type: Mapped[ReportAuditEventType] = mapped_column(
        Enum(
            ReportAuditEventType,
            values_callable=_event_values,
            native_enum=False,
            length=48,
            validate_strings=True,
        ),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="success")
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    share_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    export_job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    dashboard_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    dataset_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    dataset_version_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    dashboard_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), nullable=True
    )
    details_json: Mapped[dict[str, Any]] = mapped_column(
        "details", JSON, nullable=False, default=dict
    )

    actor: Mapped[User | None] = relationship("User", foreign_keys=[actor_id])
