"""Reusable workspace and project tenant isolation and scoping resolver."""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.core.exceptions import ForbiddenError, NotFoundError
from app.models.enums import MembershipStatus, UserStatus
from app.repositories.project_repository import ProjectRepository
from app.repositories.workspace_repository import WorkspaceRepository
from app.services.permission_service import (
    ActorIdentity,
    ProjectAccessContext,
    ProjectPermission,
    WorkspaceAccessContext,
    WorkspacePermission,
    require_project_permission,
    require_workspace_permission,
)


def resolve_workspace_access(
    db: Session,
    actor: ActorIdentity,
    workspace_id: uuid.UUID,
    *,
    permission: WorkspacePermission | None = None,
    allow_suspended_workspace: bool = False,
) -> WorkspaceAccessContext:
    """Verify actor identity, workspace existence, active membership, and optional permission."""
    if actor.status != UserStatus.ACTIVE:
        raise ForbiddenError("User identity is not active.")

    workspace = WorkspaceRepository.get_by_id(db, workspace_id)
    if workspace is None:
        raise NotFoundError("Workspace not found.")

    membership = WorkspaceRepository.get_membership(db, workspace.id, actor.user_id)
    if membership is None:
        raise ForbiddenError(
            "Access denied: user does not belong to this workspace.",
            details={"workspace_id": str(workspace.id)},
        )

    if membership.status != MembershipStatus.ACTIVE:
        raise ForbiddenError(
            "Access denied: workspace membership is suspended.",
            details={"workspace_id": str(workspace.id)},
        )

    context = WorkspaceAccessContext(
        actor=actor,
        workspace=workspace,
        workspace_membership=membership,
    )
    if permission is not None:
        require_workspace_permission(
            context,
            permission,
            allow_suspended_workspace=allow_suspended_workspace,
        )
    return context


def resolve_project_access(
    db: Session,
    actor: ActorIdentity,
    project_id: uuid.UUID,
    *,
    expected_workspace_id: uuid.UUID | None = None,
    permission: ProjectPermission | None = None,
) -> ProjectAccessContext:
    """Validate full workspace + project isolation chain before any project operation.

    Checks enforced:
    1. Project exists.
    2. Project belongs to `expected_workspace_id` when supplied.
    3. Actor has an active workspace membership in `project.workspace_id`.
    4. Actor has an active project membership OR workspace OWNER authority.
    5. Requested project permission is allowed for the actor's effective role.
    """
    if actor.status != UserStatus.ACTIVE:
        raise ForbiddenError("User identity is not active.")

    project = ProjectRepository.get_by_id(db, project_id)
    if project is None:
        raise NotFoundError("Project not found.")

    if expected_workspace_id is not None and project.workspace_id != expected_workspace_id:
        raise NotFoundError("Project not found in the requested workspace.")

    workspace = WorkspaceRepository.get_by_id(db, project.workspace_id)
    if workspace is None:
        raise NotFoundError("Workspace not found for project.")

    workspace_membership = WorkspaceRepository.get_membership(
        db, project.workspace_id, actor.user_id
    )
    if workspace_membership is None:
        raise ForbiddenError(
            "Access denied: user does not belong to the project's workspace.",
            details={"workspace_id": str(project.workspace_id), "project_id": str(project.id)},
        )

    if workspace_membership.status != MembershipStatus.ACTIVE:
        raise ForbiddenError(
            "Access denied: workspace membership is suspended.",
            details={"workspace_id": str(project.workspace_id), "project_id": str(project.id)},
        )

    project_membership = ProjectRepository.get_membership(
        db, project.workspace_id, project.id, actor.user_id
    )

    context = ProjectAccessContext(
        actor=actor,
        workspace=workspace,
        workspace_membership=workspace_membership,
        project=project,
        project_membership=project_membership,
    )

    if not context.is_workspace_owner:
        if project_membership is None:
            raise ForbiddenError(
                "Access denied: user is not assigned to this project.",
                details={"project_id": str(project.id)},
            )
        if project_membership.status != MembershipStatus.ACTIVE:
            raise ForbiddenError(
                "Access denied: project membership is suspended.",
                details={"project_id": str(project.id)},
            )

    if permission is not None:
        require_project_permission(context, permission)

    return context
