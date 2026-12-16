"""Repository for workspace-scoped Project and ProjectMembership persistence."""

from __future__ import annotations

import uuid

from sqlalchemy import asc, delete, desc, func, or_, select
from sqlalchemy.orm import Session

from app.models.enums import MembershipStatus, ProjectRole, ProjectStatus
from app.models.project import Project
from app.models.project_membership import ProjectMembership
from app.models.user import User


class ProjectRepository:
    """Data-access operations enforcing strict workspace and project isolation."""

    @staticmethod
    def get_by_id(db: Session, project_id: uuid.UUID) -> Project | None:
        return db.get(Project, project_id)

    @staticmethod
    def get_by_id_in_workspace(
        db: Session, project_id: uuid.UUID, workspace_id: uuid.UUID
    ) -> Project | None:
        stmt = select(Project).where(
            Project.id == project_id,
            Project.workspace_id == workspace_id,
        )
        return db.scalar(stmt)

    @staticmethod
    def get_by_slug(db: Session, workspace_id: uuid.UUID, slug: str) -> Project | None:
        stmt = select(Project).where(
            Project.workspace_id == workspace_id,
            Project.slug == slug.strip().lower(),
        )
        return db.scalar(stmt)

    @staticmethod
    def list_in_workspace(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        actor_user_id: uuid.UUID,
        is_workspace_owner: bool,
        status: ProjectStatus | None = None,
        search: str | None = None,
        sort_by: str = "created_at",
        sort_order: str = "desc",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Project], int]:
        base_stmt = select(Project).where(Project.workspace_id == workspace_id)

        if not is_workspace_owner:
            base_stmt = base_stmt.join(
                ProjectMembership,
                (ProjectMembership.workspace_id == Project.workspace_id)
                & (ProjectMembership.project_id == Project.id),
            ).where(
                ProjectMembership.user_id == actor_user_id,
                ProjectMembership.status == MembershipStatus.ACTIVE,
            )

        if status is not None:
            base_stmt = base_stmt.where(Project.status == status)
        if search:
            pattern = f"%{search.strip().lower()}%"
            base_stmt = base_stmt.where(
                or_(
                    func.lower(Project.name).like(pattern),
                    func.lower(Project.slug).like(pattern),
                )
            )

        total_stmt = select(func.count()).select_from(base_stmt.subquery())
        total = int(db.scalar(total_stmt) or 0)

        sort_map = {
            "name": Project.name,
            "updated_at": Project.updated_at,
            "created_at": Project.created_at,
        }
        sort_column = sort_map.get(sort_by, Project.created_at)
        order_expr = asc(sort_column) if sort_order == "asc" else desc(sort_column)

        items_stmt = base_stmt.order_by(order_expr, asc(Project.id)).limit(limit).offset(offset)
        items = list(db.scalars(items_stmt).all())
        return items, total

    @staticmethod
    def create(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        name: str,
        slug: str,
        description: str | None,
        created_by: uuid.UUID,
        status: ProjectStatus = ProjectStatus.ACTIVE,
    ) -> Project:
        project = Project(
            workspace_id=workspace_id,
            name=name.strip(),
            slug=slug.strip().lower(),
            description=description.strip() if description else None,
            status=status,
            created_by=created_by,
        )
        db.add(project)
        db.flush()
        return project

    @staticmethod
    def get_membership(
        db: Session,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> ProjectMembership | None:
        stmt = select(ProjectMembership).where(
            ProjectMembership.workspace_id == workspace_id,
            ProjectMembership.project_id == project_id,
            ProjectMembership.user_id == user_id,
        )
        return db.scalar(stmt)

    @staticmethod
    def list_memberships(
        db: Session,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        *,
        role: ProjectRole | None = None,
        status: MembershipStatus | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[tuple[ProjectMembership, User]], int]:
        base_stmt = (
            select(ProjectMembership, User)
            .join(User, User.id == ProjectMembership.user_id)
            .where(
                ProjectMembership.workspace_id == workspace_id,
                ProjectMembership.project_id == project_id,
            )
        )
        if role is not None:
            base_stmt = base_stmt.where(ProjectMembership.role == role)
        if status is not None:
            base_stmt = base_stmt.where(ProjectMembership.status == status)

        count_stmt = select(func.count()).select_from(base_stmt.subquery())
        total = int(db.scalar(count_stmt) or 0)

        items_stmt = (
            base_stmt.order_by(asc(ProjectMembership.created_at), asc(User.email))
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
        project_id: uuid.UUID,
        user_id: uuid.UUID,
        role: ProjectRole,
        status: MembershipStatus = MembershipStatus.ACTIVE,
    ) -> ProjectMembership:
        membership = ProjectMembership(
            workspace_id=workspace_id,
            project_id=project_id,
            user_id=user_id,
            role=role,
            status=status,
        )
        db.add(membership)
        db.flush()
        return membership

    @staticmethod
    def count_active_admins(
        db: Session,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        *,
        for_update: bool = False,
    ) -> int:
        stmt = select(ProjectMembership.id).where(
            ProjectMembership.workspace_id == workspace_id,
            ProjectMembership.project_id == project_id,
            ProjectMembership.role == ProjectRole.ADMIN,
            ProjectMembership.status == MembershipStatus.ACTIVE,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return len(list(db.scalars(stmt).all()))

    @staticmethod
    def list_active_project_ids_where_user_is_sole_admin(
        db: Session, workspace_id: uuid.UUID, user_id: uuid.UUID
    ) -> list[uuid.UUID]:
        """Find active projects in the workspace where user_id is the only active ADMIN."""
        user_admin_projects = list(
            db.scalars(
                select(Project.id)
                .join(
                    ProjectMembership,
                    (ProjectMembership.workspace_id == Project.workspace_id)
                    & (ProjectMembership.project_id == Project.id),
                )
                .where(
                    Project.workspace_id == workspace_id,
                    Project.status == ProjectStatus.ACTIVE,
                    ProjectMembership.user_id == user_id,
                    ProjectMembership.role == ProjectRole.ADMIN,
                    ProjectMembership.status == MembershipStatus.ACTIVE,
                )
            ).all()
        )
        sole_admin_project_ids: list[uuid.UUID] = []
        for pid in user_admin_projects:
            if ProjectRepository.count_active_admins(db, workspace_id, pid) <= 1:
                sole_admin_project_ids.append(pid)
        return sole_admin_project_ids

    @staticmethod
    def delete_membership(db: Session, membership: ProjectMembership) -> None:
        db.delete(membership)
        db.flush()

    @staticmethod
    def delete_user_memberships_in_workspace(
        db: Session, workspace_id: uuid.UUID, user_id: uuid.UUID
    ) -> int:
        stmt = delete(ProjectMembership).where(
            ProjectMembership.workspace_id == workspace_id,
            ProjectMembership.user_id == user_id,
        )
        result = db.execute(stmt)
        db.flush()
        return int(result.rowcount or 0)

    @staticmethod
    def has_dependent_artifacts(
        db: Session, workspace_id: uuid.UUID, project_id: uuid.UUID
    ) -> bool:
        """Check whether the project contains datasets before destructive operations."""
        from app.models.dataset import Dataset

        stmt = select(Dataset.id).where(
            Dataset.workspace_id == workspace_id,
            Dataset.project_id == project_id,
        )
        return db.scalar(stmt.limit(1)) is not None
