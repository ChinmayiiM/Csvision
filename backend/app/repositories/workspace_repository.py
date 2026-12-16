"""Repository for Workspace and WorkspaceMembership persistence."""

from __future__ import annotations

import uuid

from sqlalchemy import asc, desc, func, or_, select
from sqlalchemy.orm import Session

from app.models.enums import MembershipStatus, WorkspaceRole, WorkspaceStatus
from app.models.user import User
from app.models.workspace import Workspace
from app.models.workspace_membership import WorkspaceMembership


class WorkspaceRepository:
    """Data-access operations for multi-tenant workspaces and memberships."""

    @staticmethod
    def get_by_id(db: Session, workspace_id: uuid.UUID) -> Workspace | None:
        return db.get(Workspace, workspace_id)

    @staticmethod
    def get_by_slug(db: Session, slug: str) -> Workspace | None:
        stmt = select(Workspace).where(Workspace.slug == slug.strip().lower())
        return db.scalar(stmt)

    @staticmethod
    def list_for_user(
        db: Session,
        *,
        user_id: uuid.UUID,
        status: WorkspaceStatus | None = None,
        search: str | None = None,
        sort_by: str = "created_at",
        sort_order: str = "desc",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Workspace], int]:
        base_stmt = (
            select(Workspace)
            .join(
                WorkspaceMembership,
                WorkspaceMembership.workspace_id == Workspace.id,
            )
            .where(
                WorkspaceMembership.user_id == user_id,
                WorkspaceMembership.status == MembershipStatus.ACTIVE,
            )
        )

        if status is not None:
            base_stmt = base_stmt.where(Workspace.status == status)
        if search:
            pattern = f"%{search.strip().lower()}%"
            base_stmt = base_stmt.where(
                or_(
                    func.lower(Workspace.name).like(pattern),
                    func.lower(Workspace.slug).like(pattern),
                )
            )

        total_stmt = select(func.count()).select_from(base_stmt.subquery())
        total = int(db.scalar(total_stmt) or 0)

        sort_column = Workspace.name if sort_by == "name" else Workspace.created_at
        order_expr = asc(sort_column) if sort_order == "asc" else desc(sort_column)
        items_stmt = base_stmt.order_by(order_expr, asc(Workspace.id)).limit(limit).offset(offset)
        items = list(db.scalars(items_stmt).all())
        return items, total

    @staticmethod
    def create(
        db: Session,
        *,
        name: str,
        slug: str,
        description: str | None = None,
        status: WorkspaceStatus = WorkspaceStatus.ACTIVE,
    ) -> Workspace:
        workspace = Workspace(
            name=name.strip(),
            slug=slug.strip().lower(),
            description=description.strip() if description else None,
            status=status,
        )
        db.add(workspace)
        db.flush()
        return workspace

    @staticmethod
    def get_membership(
        db: Session, workspace_id: uuid.UUID, user_id: uuid.UUID
    ) -> WorkspaceMembership | None:
        stmt = select(WorkspaceMembership).where(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.user_id == user_id,
        )
        return db.scalar(stmt)

    @staticmethod
    def list_memberships(
        db: Session,
        workspace_id: uuid.UUID,
        *,
        role: WorkspaceRole | None = None,
        status: MembershipStatus | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[tuple[WorkspaceMembership, User]], int]:
        base_stmt = (
            select(WorkspaceMembership, User)
            .join(User, User.id == WorkspaceMembership.user_id)
            .where(WorkspaceMembership.workspace_id == workspace_id)
        )
        if role is not None:
            base_stmt = base_stmt.where(WorkspaceMembership.workspace_role == role)
        if status is not None:
            base_stmt = base_stmt.where(WorkspaceMembership.status == status)

        count_stmt = select(func.count()).select_from(base_stmt.subquery())
        total = int(db.scalar(count_stmt) or 0)

        items_stmt = (
            base_stmt.order_by(asc(WorkspaceMembership.created_at), asc(User.email))
            .limit(limit)
            .offset(offset)
        )
        rows = [(row[0], row[1]) for row in db.execute(items_stmt).all()]
        return rows, total

    @staticmethod
    def add_membership(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
        workspace_role: WorkspaceRole = WorkspaceRole.MEMBER,
        status: MembershipStatus = MembershipStatus.ACTIVE,
    ) -> WorkspaceMembership:
        membership = WorkspaceMembership(
            workspace_id=workspace_id,
            user_id=user_id,
            workspace_role=workspace_role,
            status=status,
        )
        db.add(membership)
        db.flush()
        return membership

    @staticmethod
    def count_active_owners(
        db: Session, workspace_id: uuid.UUID, *, for_update: bool = False
    ) -> int:
        stmt = select(WorkspaceMembership.id).where(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.workspace_role == WorkspaceRole.OWNER,
            WorkspaceMembership.status == MembershipStatus.ACTIVE,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return len(list(db.scalars(stmt).all()))

    @staticmethod
    def delete_membership(db: Session, membership: WorkspaceMembership) -> None:
        db.delete(membership)
        db.flush()
