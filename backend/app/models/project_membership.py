"""ProjectMembership ORM model enforcing project RBAC and workspace membership integrity."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import Enum, ForeignKeyConstraint, Index, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import MembershipStatus, ProjectRole

if TYPE_CHECKING:
    from app.models.project import Project
    from app.models.user import User
    from app.models.workspace_membership import WorkspaceMembership


def _role_values(enum_cls: type[ProjectRole]) -> list[str]:
    return [member.value for member in enum_cls]


def _status_values(enum_cls: type[MembershipStatus]) -> list[str]:
    return [member.value for member in enum_cls]


class ProjectMembership(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Assigns a workspace member to a specific project with an independent project role.

    Composite foreign keys guarantee at the database level that:
    1. The project belongs to `workspace_id`.
    2. The user already holds a `WorkspaceMembership` in the exact same `workspace_id`.
    """

    __tablename__ = "project_memberships"
    __table_args__ = (
        UniqueConstraint("project_id", "user_id", name="uq_project_memberships_project_id_user_id"),
        ForeignKeyConstraint(
            ["workspace_id", "project_id"],
            ["projects.workspace_id", "projects.id"],
            ondelete="RESTRICT",
            name="fk_project_memberships_workspace_project",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "user_id"],
            ["workspace_memberships.workspace_id", "workspace_memberships.user_id"],
            ondelete="RESTRICT",
            name="fk_project_memberships_workspace_member",
        ),
        Index(
            "ix_project_memberships_workspace_user_status",
            "workspace_id",
            "user_id",
            "status",
        ),
        Index(
            "ix_project_memberships_project_role_status",
            "project_id",
            "role",
            "status",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    role: Mapped[ProjectRole] = mapped_column(
        Enum(
            ProjectRole,
            values_callable=_role_values,
            native_enum=False,
            length=32,
            validate_strings=True,
        ),
        nullable=False,
        default=ProjectRole.VIEWER,
    )
    status: Mapped[MembershipStatus] = mapped_column(
        Enum(
            MembershipStatus,
            values_callable=_status_values,
            native_enum=False,
            length=32,
            validate_strings=True,
        ),
        nullable=False,
        default=MembershipStatus.ACTIVE,
    )

    project: Mapped[Project] = relationship(
        "Project",
        back_populates="memberships",
        foreign_keys=[workspace_id, project_id],
        overlaps="workspace_membership,project_memberships",
    )
    workspace_membership: Mapped[WorkspaceMembership] = relationship(
        "WorkspaceMembership",
        back_populates="project_memberships",
        foreign_keys=[workspace_id, user_id],
        overlaps="memberships,project,project_memberships",
    )
    user: Mapped[User] = relationship(
        "User",
        primaryjoin="ProjectMembership.user_id == User.id",
        foreign_keys=[user_id],
        viewonly=True,
    )
