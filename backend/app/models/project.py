"""Project ORM model scoped strictly to a single workspace."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import Enum, ForeignKey, Index, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import ProjectStatus

if TYPE_CHECKING:
    from app.models.dashboard import Dashboard
    from app.models.dataset import Dataset
    from app.models.project_membership import ProjectMembership
    from app.models.user import User
    from app.models.workspace import Workspace


def _status_values(enum_cls: type[ProjectStatus]) -> list[str]:
    return [member.value for member in enum_cls]


class Project(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Analytics project owned by one workspace with independent per-project RBAC."""

    __tablename__ = "projects"
    __table_args__ = (
        UniqueConstraint("workspace_id", "slug", name="uq_projects_workspace_id_slug"),
        UniqueConstraint("workspace_id", "id", name="uq_projects_workspace_id_id"),
        Index("ix_projects_workspace_status_created", "workspace_id", "status", "created_at"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    slug: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[ProjectStatus] = mapped_column(
        Enum(
            ProjectStatus,
            values_callable=_status_values,
            native_enum=False,
            length=32,
            validate_strings=True,
        ),
        nullable=False,
        default=ProjectStatus.ACTIVE,
        index=True,
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    workspace: Mapped[Workspace] = relationship(
        "Workspace",
        back_populates="projects",
    )
    creator: Mapped[User] = relationship(
        "User",
        back_populates="created_projects",
        foreign_keys=[created_by],
    )
    memberships: Mapped[list[ProjectMembership]] = relationship(
        "ProjectMembership",
        back_populates="project",
        foreign_keys="[ProjectMembership.workspace_id, ProjectMembership.project_id]",
        passive_deletes=True,
    )
    datasets: Mapped[list[Dataset]] = relationship(
        "Dataset",
        back_populates="project",
        foreign_keys="[Dataset.workspace_id, Dataset.project_id]",
        passive_deletes=True,
    )
    dashboards: Mapped[list[Dashboard]] = relationship(
        "Dashboard",
        back_populates="project",
        foreign_keys="[Dashboard.workspace_id, Dashboard.project_id]",
        passive_deletes=True,
    )

    @validates("name")
    def _validate_name(self, _key: str, value: str) -> str:
        return value.strip()

    @validates("slug")
    def _validate_slug(self, _key: str, value: str) -> str:
        return value.strip().lower()
