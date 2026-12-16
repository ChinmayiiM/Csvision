"""Domain service for workspace-scoped projects and project memberships."""

from __future__ import annotations

import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.models.enums import MembershipStatus, ProjectRole, ProjectStatus, UserStatus
from app.models.project import Project
from app.models.project_membership import ProjectMembership
from app.models.user import User
from app.repositories.project_repository import ProjectRepository
from app.repositories.user_repository import UserRepository
from app.repositories.workspace_repository import WorkspaceRepository
from app.services.permission_service import (
    ActorIdentity,
    ProjectPermission,
    WorkspacePermission,
)
from app.services.scoping_service import resolve_project_access, resolve_workspace_access
from app.utils.slugs import slugify_name, validate_slug


class ProjectService:
    """Transactional project lifecycle and project-level RBAC membership management."""

    @staticmethod
    def create_project(
        db: Session,
        actor: ActorIdentity,
        workspace_id: uuid.UUID,
        *,
        name: str,
        slug: str | None = None,
        description: str | None = None,
    ) -> Project:
        resolve_workspace_access(
            db,
            actor,
            workspace_id,
            permission=WorkspacePermission.CREATE_PROJECT,
        )

        cleaned_name = name.strip()
        if len(cleaned_name) < 2 or len(cleaned_name) > 150:
            raise ValidationError(
                "Project name must be between 2 and 150 characters.",
                details={"field": "name"},
            )

        resolved_slug = validate_slug(slug) if slug is not None else slugify_name(cleaned_name)

        if ProjectRepository.get_by_slug(db, workspace_id, resolved_slug) is not None:
            raise ConflictError(
                f"Project slug '{resolved_slug}' already exists in this workspace.",
                details={"field": "slug"},
            )

        try:
            project = ProjectRepository.create(
                db,
                workspace_id=workspace_id,
                name=cleaned_name,
                slug=resolved_slug,
                description=description,
                created_by=actor.user_id,
                status=ProjectStatus.ACTIVE,
            )
            ProjectRepository.add_membership(
                db,
                workspace_id=workspace_id,
                project_id=project.id,
                user_id=actor.user_id,
                role=ProjectRole.ADMIN,
                status=MembershipStatus.ACTIVE,
            )
            db.commit()
            db.refresh(project)
            return project
        except IntegrityError as exc:
            db.rollback()
            raise ConflictError(
                f"Project slug '{resolved_slug}' already exists in this workspace.",
                details={"field": "slug"},
            ) from exc

    @staticmethod
    def list_workspace_projects(
        db: Session,
        actor: ActorIdentity,
        workspace_id: uuid.UUID,
        *,
        status: ProjectStatus | None = None,
        search: str | None = None,
        sort_by: str = "created_at",
        sort_order: str = "desc",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Project], int]:
        context = resolve_workspace_access(
            db,
            actor,
            workspace_id,
            permission=WorkspacePermission.VIEW_WORKSPACE,
        )
        return ProjectRepository.list_in_workspace(
            db,
            workspace_id=workspace_id,
            actor_user_id=actor.user_id,
            is_workspace_owner=context.is_workspace_owner,
            status=status,
            search=search,
            sort_by=sort_by,
            sort_order=sort_order,
            limit=limit,
            offset=offset,
        )

    @staticmethod
    def get_project(
        db: Session,
        actor: ActorIdentity,
        project_id: uuid.UUID,
        *,
        expected_workspace_id: uuid.UUID | None = None,
    ) -> Project:
        context = resolve_project_access(
            db,
            actor,
            project_id,
            expected_workspace_id=expected_workspace_id,
            permission=ProjectPermission.VIEW_PROJECT,
        )
        return context.project

    @staticmethod
    def update_project(
        db: Session,
        actor: ActorIdentity,
        project_id: uuid.UUID,
        *,
        name: str | None = None,
        description: str | None = None,
        description_set: bool = False,
        status: ProjectStatus | None = None,
        expected_workspace_id: uuid.UUID | None = None,
    ) -> Project:
        context = resolve_project_access(
            db,
            actor,
            project_id,
            expected_workspace_id=expected_workspace_id,
            permission=ProjectPermission.MANAGE_PROJECT_SETTINGS,
        )
        project = context.project

        if (
            project.status == ProjectStatus.ARCHIVED
            and status != ProjectStatus.ACTIVE
            and (name is not None or description_set)
        ):
            raise ConflictError(
                "Archived projects cannot be modified until restored to active status.",
                details={"project_id": str(project.id)},
            )

        if name is not None:
            cleaned_name = name.strip()
            if len(cleaned_name) < 2 or len(cleaned_name) > 150:
                raise ValidationError(
                    "Project name must be between 2 and 150 characters.",
                    details={"field": "name"},
                )
            project.name = cleaned_name

        if description_set:
            project.description = description.strip() if description else None

        if status is not None:
            project.status = status

        db.commit()
        db.refresh(project)
        return project

    @staticmethod
    def archive_project(
        db: Session,
        actor: ActorIdentity,
        project_id: uuid.UUID,
        *,
        expected_workspace_id: uuid.UUID | None = None,
    ) -> Project:
        """Archive a project softly instead of destroying historical datasets/dashboards."""
        context = resolve_project_access(
            db,
            actor,
            project_id,
            expected_workspace_id=expected_workspace_id,
            permission=ProjectPermission.MANAGE_PROJECT_SETTINGS,
        )
        project = context.project

        if project.status == ProjectStatus.ARCHIVED:
            raise ConflictError(
                "Project is already archived.",
                details={"project_id": str(project.id)},
            )

        # Future phases can attach dataset/dashboard preservation checks here.
        _ = ProjectRepository.has_dependent_artifacts(db, context.workspace.id, project.id)
        project.status = ProjectStatus.ARCHIVED
        db.commit()
        db.refresh(project)
        return project

    @staticmethod
    def list_members(
        db: Session,
        actor: ActorIdentity,
        project_id: uuid.UUID,
        *,
        role: ProjectRole | None = None,
        status: MembershipStatus | None = None,
        limit: int = 20,
        offset: int = 0,
        expected_workspace_id: uuid.UUID | None = None,
    ) -> tuple[list[tuple[ProjectMembership, User]], int]:
        context = resolve_project_access(
            db,
            actor,
            project_id,
            expected_workspace_id=expected_workspace_id,
            permission=ProjectPermission.VIEW_PROJECT,
        )
        return ProjectRepository.list_memberships(
            db,
            context.workspace.id,
            context.project.id,
            role=role,
            status=status,
            limit=limit,
            offset=offset,
        )

    @staticmethod
    def add_member(
        db: Session,
        actor: ActorIdentity,
        project_id: uuid.UUID,
        *,
        user_id: uuid.UUID,
        role: ProjectRole,
        expected_workspace_id: uuid.UUID | None = None,
    ) -> tuple[ProjectMembership, User]:
        context = resolve_project_access(
            db,
            actor,
            project_id,
            expected_workspace_id=expected_workspace_id,
            permission=ProjectPermission.MANAGE_PROJECT_MEMBERSHIPS,
        )

        target_user = UserRepository.get_by_id(db, user_id)
        if target_user is None:
            raise NotFoundError("Target user identity not found.")
        if target_user.status != UserStatus.ACTIVE:
            raise ValidationError(
                "Cannot assign an inactive or suspended user to a project.",
                details={"user_id": str(user_id)},
            )

        workspace_membership = WorkspaceRepository.get_membership(db, context.workspace.id, user_id)
        if workspace_membership is None or workspace_membership.status != MembershipStatus.ACTIVE:
            raise ForbiddenError(
                "Only active members of the project's workspace may be assigned to this project.",
                details={"workspace_id": str(context.workspace.id), "user_id": str(user_id)},
            )

        if (
            ProjectRepository.get_membership(db, context.workspace.id, context.project.id, user_id)
            is not None
        ):
            raise ConflictError(
                "User is already a member of this project.",
                details={"project_id": str(context.project.id), "user_id": str(user_id)},
            )

        try:
            membership = ProjectRepository.add_membership(
                db,
                workspace_id=context.workspace.id,
                project_id=context.project.id,
                user_id=user_id,
                role=role,
                status=MembershipStatus.ACTIVE,
            )
            db.commit()
            db.refresh(membership)
            return membership, target_user
        except IntegrityError as exc:
            db.rollback()
            raise ConflictError("User is already a member of this project.") from exc

    @staticmethod
    def update_member(
        db: Session,
        actor: ActorIdentity,
        project_id: uuid.UUID,
        target_user_id: uuid.UUID,
        *,
        role: ProjectRole | None = None,
        status: MembershipStatus | None = None,
        expected_workspace_id: uuid.UUID | None = None,
    ) -> tuple[ProjectMembership, User]:
        context = resolve_project_access(
            db,
            actor,
            project_id,
            expected_workspace_id=expected_workspace_id,
            permission=ProjectPermission.MANAGE_PROJECT_MEMBERSHIPS,
        )

        membership = ProjectRepository.get_membership(
            db, context.workspace.id, context.project.id, target_user_id
        )
        if membership is None:
            raise NotFoundError("Project membership not found.")

        target_user = UserRepository.get_by_id(db, target_user_id)
        if target_user is None:
            raise NotFoundError("Target user identity not found.")

        is_active_admin = (
            membership.role == ProjectRole.ADMIN and membership.status == MembershipStatus.ACTIVE
        )
        demoting_admin = role is not None and role != ProjectRole.ADMIN
        suspending_admin = status is not None and status != MembershipStatus.ACTIVE

        if is_active_admin and (demoting_admin or suspending_admin):
            active_admins = ProjectRepository.count_active_admins(
                db, context.workspace.id, context.project.id, for_update=True
            )
            if active_admins <= 1:
                raise ConflictError(
                    "Cannot demote or suspend the final active project administrator.",
                    details={
                        "project_id": str(context.project.id),
                        "user_id": str(target_user_id),
                    },
                )

        if status == MembershipStatus.ACTIVE:
            ws_member = WorkspaceRepository.get_membership(db, context.workspace.id, target_user_id)
            if (
                target_user.status != UserStatus.ACTIVE
                or ws_member is None
                or ws_member.status != MembershipStatus.ACTIVE
            ):
                raise ValidationError(
                    "Cannot activate project membership without an active user and workspace "
                    "membership.",
                    details={"user_id": str(target_user_id)},
                )

        if role is not None:
            membership.role = role
        if status is not None:
            membership.status = status

        db.commit()
        db.refresh(membership)
        return membership, target_user

    @staticmethod
    def remove_member(
        db: Session,
        actor: ActorIdentity,
        project_id: uuid.UUID,
        target_user_id: uuid.UUID,
        *,
        expected_workspace_id: uuid.UUID | None = None,
    ) -> None:
        context = resolve_project_access(
            db,
            actor,
            project_id,
            expected_workspace_id=expected_workspace_id,
            permission=ProjectPermission.MANAGE_PROJECT_MEMBERSHIPS,
        )

        membership = ProjectRepository.get_membership(
            db, context.workspace.id, context.project.id, target_user_id
        )
        if membership is None:
            raise NotFoundError("Project membership not found.")

        if membership.role == ProjectRole.ADMIN and membership.status == MembershipStatus.ACTIVE:
            active_admins = ProjectRepository.count_active_admins(
                db, context.workspace.id, context.project.id, for_update=True
            )
            if active_admins <= 1:
                raise ConflictError(
                    "Cannot remove the final active project administrator.",
                    details={
                        "project_id": str(context.project.id),
                        "user_id": str(target_user_id),
                    },
                )

        ProjectRepository.delete_membership(db, membership)
        db.commit()
