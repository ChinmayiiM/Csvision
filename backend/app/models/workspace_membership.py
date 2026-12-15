"""WorkspaceMembership ORM model binding users to tenant workspaces."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import Enum, ForeignKey, Index, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import MembershipStatus, WorkspaceRole

if TYPE_CHECKING:
    from app.models.project_membership import ProjectMembership
    from app.models.user import User
    from app.models.workspace import Workspace


def _role_values(enum_cls: type[WorkspaceRole]) -> list[str]:
    return [member.value for member in enum_cls]


def _status_values(enum_cls: type[MembershipStatus]) -> list[str]:
    return [member.value for member in enum_cls]


class WorkspaceMembership(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Associates a user identity with a workspace and workspace-level role."""

    __tablename__ = "workspace_memberships"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "user_id",
            name="uq_workspace_memberships_workspace_id_user_id",
        ),
        Index(
            "ix_workspace_memberships_workspace_role_status",
            "workspace_id",
            "workspace_role",
            "status",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    workspace_role: Mapped[WorkspaceRole] = mapped_column(
        Enum(
            WorkspaceRole,
            values_callable=_role_values,
            native_enum=False,
            length=32,
            validate_strings=True,
        ),
        nullable=False,
        default=WorkspaceRole.MEMBER,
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

    workspace: Mapped[Workspace] = relationship(
        "Workspace",
        back_populates="memberships",
    )
    user: Mapped[User] = relationship(
        "User",
        back_populates="workspace_memberships",
    )
    project_memberships: Mapped[list[ProjectMembership]] = relationship(
        "ProjectMembership",
        back_populates="workspace_membership",
        foreign_keys="[ProjectMembership.workspace_id, ProjectMembership.user_id]",
        overlaps="memberships,project",
        passive_deletes=True,
    )
