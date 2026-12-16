"""Centralized role and permission evaluation engine.

Decouples authorization policy from authentication mechanisms and HTTP transport.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from app.core.exceptions import ForbiddenError
from app.models.enums import (
    MembershipStatus,
    ProjectRole,
    ProjectStatus,
    UserStatus,
    WorkspaceRole,
    WorkspaceStatus,
)
from app.models.project import Project
from app.models.project_membership import ProjectMembership
from app.models.workspace import Workspace
from app.models.workspace_membership import WorkspaceMembership


class WorkspacePermission(StrEnum):
    """Capabilities governed at the workspace tier."""

    VIEW_WORKSPACE = "workspace:view"
    MANAGE_WORKSPACE = "workspace:manage"
    VIEW_WORKSPACE_MEMBERS = "workspace:members:view"
    MANAGE_WORKSPACE_MEMBERS = "workspace:members:manage"
    CREATE_PROJECT = "workspace:projects:create"
    LIST_ALL_WORKSPACE_PROJECTS = "workspace:projects:list_all"
    MANAGE_TASKS = "workspace:tasks:manage"


class ProjectPermission(StrEnum):
    """Capabilities governed at the project tier (prepared across Phases 2-10)."""

    VIEW_PROJECT = "project:view"
    MANAGE_PROJECT_SETTINGS = "project:settings:manage"
    MANAGE_PROJECT_MEMBERSHIPS = "project:members:manage"
    UPLOAD_DATASET = "dataset:upload"
    CLEAN_DATASET = "dataset:clean"
    MANAGE_DATASET_VERSIONS = "dataset:versions:manage"
    CREATE_CUSTOMIZE_DASHBOARD = "dashboard:edit"
    PUBLISH_DASHBOARD = "dashboard:publish"
    VIEW_PUBLISHED_DASHBOARD = "dashboard:view_published"
    APPLY_FILTERS = "analytics:filter"
    INSPECT_DATA = "dataset:inspect"
    EXPORT_REPORT = "report:export"
    MANAGE_TASKS = "project:tasks:manage"


WORKSPACE_ROLE_PERMISSIONS: dict[WorkspaceRole, frozenset[WorkspacePermission]] = {
    WorkspaceRole.OWNER: frozenset(WorkspacePermission),
    WorkspaceRole.MEMBER: frozenset(
        {
            WorkspacePermission.VIEW_WORKSPACE,
            WorkspacePermission.VIEW_WORKSPACE_MEMBERS,
        }
    ),
}

PROJECT_ROLE_PERMISSIONS: dict[ProjectRole, frozenset[ProjectPermission]] = {
    ProjectRole.ADMIN: frozenset(ProjectPermission),
    ProjectRole.EDITOR: frozenset(
        {
            ProjectPermission.VIEW_PROJECT,
            ProjectPermission.UPLOAD_DATASET,
            ProjectPermission.CLEAN_DATASET,
            ProjectPermission.MANAGE_DATASET_VERSIONS,
            ProjectPermission.CREATE_CUSTOMIZE_DASHBOARD,
            ProjectPermission.VIEW_PUBLISHED_DASHBOARD,
            ProjectPermission.APPLY_FILTERS,
            ProjectPermission.INSPECT_DATA,
            ProjectPermission.EXPORT_REPORT,
        }
    ),
    ProjectRole.VIEWER: frozenset(
        {
            ProjectPermission.VIEW_PROJECT,
            ProjectPermission.VIEW_PUBLISHED_DASHBOARD,
            ProjectPermission.APPLY_FILTERS,
            ProjectPermission.INSPECT_DATA,
            ProjectPermission.EXPORT_REPORT,
        }
    ),
}

_ARCHIVED_PROJECT_ALLOWED_PERMISSIONS: frozenset[ProjectPermission] = frozenset(
    {
        ProjectPermission.VIEW_PROJECT,
        ProjectPermission.MANAGE_PROJECT_SETTINGS,
        ProjectPermission.VIEW_PUBLISHED_DASHBOARD,
        ProjectPermission.APPLY_FILTERS,
        ProjectPermission.INSPECT_DATA,
        ProjectPermission.EXPORT_REPORT,
    }
)


@dataclass(frozen=True, slots=True)
class ActorIdentity:
    """Resolved authenticated (or isolated test-only) actor identity."""

    user_id: uuid.UUID
    email: str
    full_name: str
    status: UserStatus
    auth_mode: Literal["development_fixed", "jwt"]
    session_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class WorkspaceAccessContext:
    """Verified workspace scoping and role context for an actor."""

    actor: ActorIdentity
    workspace: Workspace
    workspace_membership: WorkspaceMembership

    @property
    def is_workspace_owner(self) -> bool:
        return (
            self.workspace_membership.status == MembershipStatus.ACTIVE
            and self.workspace_membership.workspace_role == WorkspaceRole.OWNER
        )


@dataclass(frozen=True, slots=True)
class ProjectAccessContext:
    """Verified workspace + project scoping and role context for an actor."""

    actor: ActorIdentity
    workspace: Workspace
    workspace_membership: WorkspaceMembership
    project: Project
    project_membership: ProjectMembership | None

    @property
    def is_workspace_owner(self) -> bool:
        return (
            self.workspace_membership.status == MembershipStatus.ACTIVE
            and self.workspace_membership.workspace_role == WorkspaceRole.OWNER
        )

    @property
    def effective_project_role(self) -> ProjectRole | None:
        if self.is_workspace_owner:
            return ProjectRole.ADMIN
        if (
            self.project_membership is not None
            and self.project_membership.status == MembershipStatus.ACTIVE
        ):
            return self.project_membership.role
        return None


@dataclass(frozen=True, slots=True)
class PermissionDecision:
    """Explicit authorization decision containing outcome and human-readable reason."""

    allowed: bool
    reason: str
    permission: str


def evaluate_workspace_permission(
    context: WorkspaceAccessContext,
    permission: WorkspacePermission,
    *,
    allow_suspended_workspace: bool = False,
) -> PermissionDecision:
    """Evaluate whether the actor holds the requested workspace-level permission."""
    if context.actor.status != UserStatus.ACTIVE:
        return PermissionDecision(
            allowed=False,
            reason="User identity is not active.",
            permission=permission.value,
        )

    if context.workspace_membership.workspace_id != context.workspace.id:
        return PermissionDecision(
            allowed=False,
            reason="Workspace membership does not match target workspace.",
            permission=permission.value,
        )

    if context.workspace_membership.status != MembershipStatus.ACTIVE:
        return PermissionDecision(
            allowed=False,
            reason="Workspace membership is suspended or inactive.",
            permission=permission.value,
        )

    if (
        context.workspace.status != WorkspaceStatus.ACTIVE
        and not allow_suspended_workspace
        and permission != WorkspacePermission.MANAGE_WORKSPACE
    ):
        return PermissionDecision(
            allowed=False,
            reason="Workspace is suspended.",
            permission=permission.value,
        )

    role_perms = WORKSPACE_ROLE_PERMISSIONS.get(
        context.workspace_membership.workspace_role, frozenset()
    )
    if permission not in role_perms:
        return PermissionDecision(
            allowed=False,
            reason=(
                f"Workspace role '{context.workspace_membership.workspace_role.value}' "
                f"does not permit '{permission.value}'."
            ),
            permission=permission.value,
        )

    return PermissionDecision(
        allowed=True,
        reason="Workspace permission granted.",
        permission=permission.value,
    )


def require_workspace_permission(
    context: WorkspaceAccessContext,
    permission: WorkspacePermission,
    *,
    allow_suspended_workspace: bool = False,
) -> None:
    """Enforce a workspace-level permission or raise ForbiddenError."""
    decision = evaluate_workspace_permission(
        context,
        permission,
        allow_suspended_workspace=allow_suspended_workspace,
    )
    if not decision.allowed:
        raise ForbiddenError(
            decision.reason,
            details={"permission": decision.permission, "workspace_id": str(context.workspace.id)},
        )


def evaluate_project_permission(
    context: ProjectAccessContext,
    permission: ProjectPermission,
) -> PermissionDecision:
    """Evaluate whether the actor holds the requested project-level permission."""
    if context.actor.status != UserStatus.ACTIVE:
        return PermissionDecision(
            allowed=False,
            reason="User identity is not active.",
            permission=permission.value,
        )

    if context.project.workspace_id != context.workspace.id:
        return PermissionDecision(
            allowed=False,
            reason="Project does not belong to the resolved workspace.",
            permission=permission.value,
        )

    if context.workspace_membership.workspace_id != context.workspace.id:
        return PermissionDecision(
            allowed=False,
            reason="Workspace membership does not match project workspace.",
            permission=permission.value,
        )

    if context.workspace_membership.status != MembershipStatus.ACTIVE:
        return PermissionDecision(
            allowed=False,
            reason="Workspace membership is suspended or inactive.",
            permission=permission.value,
        )

    if context.workspace.status != WorkspaceStatus.ACTIVE:
        return PermissionDecision(
            allowed=False,
            reason="Workspace is suspended.",
            permission=permission.value,
        )

    if (
        context.project.status == ProjectStatus.ARCHIVED
        and permission not in _ARCHIVED_PROJECT_ALLOWED_PERMISSIONS
    ):
        return PermissionDecision(
            allowed=False,
            reason=f"Project is archived; '{permission.value}' requires restoring the project.",
            permission=permission.value,
        )

    if context.is_workspace_owner:
        return PermissionDecision(
            allowed=True,
            reason="Granted via workspace OWNER authority.",
            permission=permission.value,
        )

    if context.project_membership is None:
        return PermissionDecision(
            allowed=False,
            reason="User is not assigned to this project.",
            permission=permission.value,
        )

    if (
        context.project_membership.project_id != context.project.id
        or context.project_membership.workspace_id != context.workspace.id
    ):
        return PermissionDecision(
            allowed=False,
            reason="Project membership does not match target project or workspace.",
            permission=permission.value,
        )

    if context.project_membership.status != MembershipStatus.ACTIVE:
        return PermissionDecision(
            allowed=False,
            reason="Project membership is suspended or inactive.",
            permission=permission.value,
        )

    role_perms = PROJECT_ROLE_PERMISSIONS.get(context.project_membership.role, frozenset())
    if permission not in role_perms:
        return PermissionDecision(
            allowed=False,
            reason=(
                f"Project role '{context.project_membership.role.value}' "
                f"does not permit '{permission.value}'."
            ),
            permission=permission.value,
        )

    return PermissionDecision(
        allowed=True,
        reason=f"Granted via project role '{context.project_membership.role.value}'.",
        permission=permission.value,
    )


def require_project_permission(
    context: ProjectAccessContext,
    permission: ProjectPermission,
) -> None:
    """Enforce a project-level permission or raise ForbiddenError."""
    decision = evaluate_project_permission(context, permission)
    if not decision.allowed:
        raise ForbiddenError(
            decision.reason,
            details={
                "permission": decision.permission,
                "workspace_id": str(context.workspace.id),
                "project_id": str(context.project.id),
            },
        )
