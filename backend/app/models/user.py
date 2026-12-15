"""User identity ORM model (without authentication credentials)."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, Enum, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import UserStatus

if TYPE_CHECKING:
    from app.models.project import Project
    from app.models.project_membership import ProjectMembership
    from app.models.workspace_membership import WorkspaceMembership


def _enum_values(enum_cls: type[UserStatus]) -> list[str]:
    return [member.value for member in enum_cls]


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Platform user identity record decoupled from authentication mechanisms."""

    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(150), nullable=False)
    status: Mapped[UserStatus] = mapped_column(
        Enum(
            UserStatus,
            values_callable=_enum_values,
            native_enum=False,
            length=32,
            validate_strings=True,
        ),
        nullable=False,
        default=UserStatus.ACTIVE,
        index=True,
    )
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    password_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    email_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failed_login_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    workspace_memberships: Mapped[list[WorkspaceMembership]] = relationship(
        "WorkspaceMembership",
        back_populates="user",
        passive_deletes=True,
    )
    project_memberships: Mapped[list[ProjectMembership]] = relationship(
        "ProjectMembership",
        primaryjoin="User.id == ProjectMembership.user_id",
        foreign_keys="ProjectMembership.user_id",
        viewonly=True,
    )
    created_projects: Mapped[list[Project]] = relationship(
        "Project",
        back_populates="creator",
        foreign_keys="Project.created_by",
        passive_deletes=True,
    )

    @validates("email")
    def _normalize_email(self, _key: str, value: str) -> str:
        return value.strip().lower()

    @validates("full_name")
    def _normalize_full_name(self, _key: str, value: str) -> str:
        return " ".join(value.strip().split())
