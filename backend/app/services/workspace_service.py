"""Domain service for multi-tenant workspaces and workspace memberships."""

from __future__ import annotations

import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.models.enums import MembershipStatus, UserStatus, WorkspaceRole, WorkspaceStatus
from app.models.user import User
from app.models.workspace import Workspace
from app.models.workspace_membership import WorkspaceMembership
from app.repositories.project_repository import ProjectRepository
from app.repositories.user_repository import UserRepository
from app.repositories.workspace_repository import WorkspaceRepository
from app.services.permission_service import ActorIdentity, WorkspacePermission
from app.services.scoping_service import resolve_workspace_access
from app.services.user_service import normalize_email
from app.utils.slugs import slugify_name, validate_slug


class WorkspaceService:
    """Transactional workspace and workspace membership management."""

    @staticmethod
    def create_workspace(
        db: Session,
        actor: ActorIdentity,
        *,
        name: str,
        slug: str | None = None,
        description: str | None = None,
    ) -> Workspace:
        if actor.status != UserStatus.ACTIVE:
            raise ForbiddenError("Only active users can create workspaces.")

        cleaned_name = name.strip()
        if len(cleaned_name) < 2 or len(cleaned_name) > 120:
            raise ValidationError(
                "Workspace name must be between 2 and 120 characters.",
                details={"field": "name"},
            )

        resolved_slug = validate_slug(slug) if slug is not None else slugify_name(cleaned_name)

        if WorkspaceRepository.get_by_slug(db, resolved_slug) is not None:
            raise ConflictError(
                f"Workspace slug '{resolved_slug}' is already in use.",
                details={"field": "slug"},
            )

        try:
            workspace = WorkspaceRepository.create(
                db,
                name=cleaned_name,
                slug=resolved_slug,
                description=description,
                status=WorkspaceStatus.ACTIVE,
            )
            WorkspaceRepository.add_membership(
                db,
                workspace_id=workspace.id,
                user_id=actor.user_id,
                workspace_role=WorkspaceRole.OWNER,
                status=MembershipStatus.ACTIVE,
            )
            db.commit()
            db.refresh(workspace)
            return workspace
        except IntegrityError as exc:
            db.rollback()
            raise ConflictError(
                f"Workspace slug '{resolved_slug}' is already in use.",
                details={"field": "slug"},
            ) from exc

    @staticmethod
    def list_workspaces(
        db: Session,
        actor: ActorIdentity,
        *,
        status: WorkspaceStatus | None = None,
        search: str | None = None,
        sort_by: str = "created_at",
        sort_order: str = "desc",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Workspace], int]:
        if actor.status != UserStatus.ACTIVE:
            raise ForbiddenError("User identity is not active.")
        return WorkspaceRepository.list_for_user(
            db,
            user_id=actor.user_id,
            status=status,
            search=search,
            sort_by=sort_by,
            sort_order=sort_order,
            limit=limit,
            offset=offset,
        )

    @staticmethod
    def get_workspace(db: Session, actor: ActorIdentity, workspace_id: uuid.UUID) -> Workspace:
        context = resolve_workspace_access(
            db,
            actor,
            workspace_id,
            permission=WorkspacePermission.VIEW_WORKSPACE,
            allow_suspended_workspace=True,
        )
        return context.workspace

    @staticmethod
    def update_workspace(
        db: Session,
        actor: ActorIdentity,
        workspace_id: uuid.UUID,
        *,
        name: str | None = None,
        description: str | None = None,
        description_set: bool = False,
        status: WorkspaceStatus | None = None,
    ) -> Workspace:
        context = resolve_workspace_access(
            db,
            actor,
            workspace_id,
            permission=WorkspacePermission.MANAGE_WORKSPACE,
            allow_suspended_workspace=True,
        )
        workspace = context.workspace

        if name is not None:
            cleaned_name = name.strip()
            if len(cleaned_name) < 2 or len(cleaned_name) > 120:
                raise ValidationError(
                    "Workspace name must be between 2 and 120 characters.",
                    details={"field": "name"},
                )
            workspace.name = cleaned_name

        if description_set:
            workspace.description = description.strip() if description else None

        if status is not None:
            workspace.status = status

        db.commit()
        db.refresh(workspace)
        return workspace

    @staticmethod
    def list_members(
        db: Session,
        actor: ActorIdentity,
        workspace_id: uuid.UUID,
        *,
        role: WorkspaceRole | None = None,
        status: MembershipStatus | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[tuple[WorkspaceMembership, User]], int]:
        resolve_workspace_access(
            db,
            actor,
            workspace_id,
            permission=WorkspacePermission.VIEW_WORKSPACE_MEMBERS,
        )
        return WorkspaceRepository.list_memberships(
            db,
            workspace_id,
            role=role,
            status=status,
            limit=limit,
            offset=offset,
        )

    @staticmethod
    def add_member(
        db: Session,
        actor: ActorIdentity,
        workspace_id: uuid.UUID,
        *,
        email: str,
        full_name: str | None = None,
        workspace_role: WorkspaceRole = WorkspaceRole.MEMBER,
    ) -> tuple[WorkspaceMembership, User]:
        resolve_workspace_access(
            db,
            actor,
            workspace_id,
            permission=WorkspacePermission.MANAGE_WORKSPACE_MEMBERS,
        )

        normalized_email = normalize_email(email)
        user = UserRepository.get_by_email(db, normalized_email)

        if user is None:
            if not full_name or len(" ".join(full_name.strip().split())) < 2:
                raise ValidationError(
                    "full_name (at least 2 characters) is required when adding a new user.",
                    details={"field": "full_name"},
                )
            user = UserRepository.create(
                db,
                email=normalized_email,
                full_name=full_name,
                status=UserStatus.ACTIVE,
            )
        elif user.status != UserStatus.ACTIVE:
            raise ValidationError(
                "Cannot assign an inactive or suspended user to a workspace.",
                details={"user_id": str(user.id)},
            )

        if WorkspaceRepository.get_membership(db, workspace_id, user.id) is not None:
            raise ConflictError(
                "User is already a member of this workspace.",
                details={"workspace_id": str(workspace_id), "user_id": str(user.id)},
            )

        try:
            membership = WorkspaceRepository.add_membership(
                db,
                workspace_id=workspace_id,
                user_id=user.id,
                workspace_role=workspace_role,
                status=MembershipStatus.ACTIVE,
            )
            db.commit()
            db.refresh(membership)
            db.refresh(user)
            return membership, user
        except IntegrityError as exc:
            db.rollback()
            raise ConflictError("User is already a member of this workspace.") from exc

    @staticmethod
    def update_member(
        db: Session,
        actor: ActorIdentity,
        workspace_id: uuid.UUID,
        target_user_id: uuid.UUID,
        *,
        workspace_role: WorkspaceRole | None = None,
        status: MembershipStatus | None = None,
    ) -> tuple[WorkspaceMembership, User]:
        resolve_workspace_access(
            db,
            actor,
            workspace_id,
            permission=WorkspacePermission.MANAGE_WORKSPACE_MEMBERS,
        )

        membership = WorkspaceRepository.get_membership(db, workspace_id, target_user_id)
        if membership is None:
            raise NotFoundError("Workspace membership not found.")

        user = UserRepository.get_by_id(db, target_user_id)
        if user is None:
            raise NotFoundError("User identity not found.")

        is_active_owner = (
            membership.workspace_role == WorkspaceRole.OWNER
            and membership.status == MembershipStatus.ACTIVE
        )
        demoting_owner = workspace_role is not None and workspace_role != WorkspaceRole.OWNER
        suspending_owner = status is not None and status != MembershipStatus.ACTIVE

        if is_active_owner and (demoting_owner or suspending_owner):
            active_owners = WorkspaceRepository.count_active_owners(
                db, workspace_id, for_update=True
            )
            if active_owners <= 1:
                raise ConflictError(
                    "Cannot demote or suspend the final active workspace owner.",
                    details={"workspace_id": str(workspace_id), "user_id": str(target_user_id)},
                )

        if status == MembershipStatus.ACTIVE and user.status != UserStatus.ACTIVE:
            raise ValidationError(
                "Cannot activate membership for an inactive or suspended user.",
                details={"user_id": str(target_user_id)},
            )

        if workspace_role is not None:
            membership.workspace_role = workspace_role
        if status is not None:
            membership.status = status

        db.commit()
        db.refresh(membership)
        return membership, user

    @staticmethod
    def remove_member(
        db: Session,
        actor: ActorIdentity,
        workspace_id: uuid.UUID,
        target_user_id: uuid.UUID,
    ) -> None:
        resolve_workspace_access(
            db,
            actor,
            workspace_id,
            permission=WorkspacePermission.MANAGE_WORKSPACE_MEMBERS,
        )

        membership = WorkspaceRepository.get_membership(db, workspace_id, target_user_id)
        if membership is None:
            raise NotFoundError("Workspace membership not found.")

        if (
            membership.workspace_role == WorkspaceRole.OWNER
            and membership.status == MembershipStatus.ACTIVE
        ):
            active_owners = WorkspaceRepository.count_active_owners(
                db, workspace_id, for_update=True
            )
            if active_owners <= 1:
                raise ConflictError(
                    "Cannot remove the final active workspace owner.",
                    details={"workspace_id": str(workspace_id), "user_id": str(target_user_id)},
                )

        sole_admin_projects = ProjectRepository.list_active_project_ids_where_user_is_sole_admin(
            db, workspace_id, target_user_id
        )
        if sole_admin_projects:
            raise ConflictError(
                "Cannot remove workspace member who is the sole active administrator of one or "
                "more active projects.",
                details={"project_ids": [str(pid) for pid in sole_admin_projects]},
            )

        ProjectRepository.delete_user_memberships_in_workspace(db, workspace_id, target_user_id)
        WorkspaceRepository.delete_membership(db, membership)
        db.commit()
