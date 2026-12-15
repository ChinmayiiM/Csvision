"""Workspace ORM model representing an isolated tenant company."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import Enum, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import WorkspaceStatus

if TYPE_CHECKING:
    from app.models.project import Project
    from app.models.workspace_membership import WorkspaceMembership


def _enum_values(enum_cls: type[WorkspaceStatus]) -> list[str]:
    return [member.value for member in enum_cls]


class Workspace(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Multi-tenant workspace isolating users, projects, datasets, and dashboards."""

    __tablename__ = "workspaces"

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    slug: Mapped[str] = mapped_column(String(80), nullable=False, unique=True, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[WorkspaceStatus] = mapped_column(
        Enum(
            WorkspaceStatus,
            values_callable=_enum_values,
            native_enum=False,
            length=32,
            validate_strings=True,
        ),
        nullable=False,
        default=WorkspaceStatus.ACTIVE,
        index=True,
    )

    memberships: Mapped[list[WorkspaceMembership]] = relationship(
        "WorkspaceMembership",
        back_populates="workspace",
        passive_deletes=True,
    )
    projects: Mapped[list[Project]] = relationship(
        "Project",
        back_populates="workspace",
        passive_deletes=True,
    )

    @validates("name")
    def _validate_name(self, _key: str, value: str) -> str:
        return value.strip()

    @validates("slug")
    def _validate_slug(self, _key: str, value: str) -> str:
        return value.strip().lower()
