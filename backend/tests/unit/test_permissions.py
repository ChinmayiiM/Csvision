"""Unit tests for the centralized role and permission policy engine."""

from __future__ import annotations

import uuid

import pytest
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
from app.services.permission_service import (
    ActorIdentity,
    ProjectAccessContext,
    ProjectPermission,
    WorkspaceAccessContext,
    WorkspacePermission,
    evaluate_project_permission,
    evaluate_workspace_permission,
    require_project_permission,
    require_workspace_permission,
)


def _make_actor(status: UserStatus = UserStatus.ACTIVE) -> ActorIdentity:
    return ActorIdentity(
        user_id=uuid.uuid4(),
        email="actor@example.com",
        full_name="Actor User",
        status=status,
        auth_mode="development_fixed",
    )


def _make_project_context(
    *,
    user_status: UserStatus = UserStatus.ACTIVE,
    workspace_status: WorkspaceStatus = WorkspaceStatus.ACTIVE,
    workspace_role: WorkspaceRole = WorkspaceRole.MEMBER,
    ws_membership_status: MembershipStatus = MembershipStatus.ACTIVE,
    project_status: ProjectStatus = ProjectStatus.ACTIVE,
    project_role: ProjectRole | None = ProjectRole.VIEWER,
    proj_membership_status: MembershipStatus = MembershipStatus.ACTIVE,
) -> ProjectAccessContext:
    actor = _make_actor(status=user_status)
    ws_id = uuid.uuid4()
    proj_id = uuid.uuid4()
    workspace = Workspace(id=ws_id, name="Acme", slug="acme", status=workspace_status)
    ws_member = WorkspaceMembership(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        user_id=actor.user_id,
        workspace_role=workspace_role,
        status=ws_membership_status,
    )
    project = Project(
        id=proj_id,
        workspace_id=ws_id,
        name="Analytics",
        slug="analytics",
        status=project_status,
        created_by=actor.user_id,
    )
    proj_member = (
        ProjectMembership(
            id=uuid.uuid4(),
            workspace_id=ws_id,
            project_id=proj_id,
            user_id=actor.user_id,
            role=project_role,
            status=proj_membership_status,
        )
        if project_role is not None
        else None
    )
    return ProjectAccessContext(
        actor=actor,
        workspace=workspace,
        workspace_membership=ws_member,
        project=project,
        project_membership=proj_member,
    )


def test_project_admin_has_all_project_permissions() -> None:
    ctx = _make_project_context(project_role=ProjectRole.ADMIN)
    for perm in ProjectPermission:
        assert evaluate_project_permission(ctx, perm).allowed is True


def test_project_editor_permissions_and_denials() -> None:
    ctx = _make_project_context(project_role=ProjectRole.EDITOR)
    allowed = {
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
    denied = {
        ProjectPermission.MANAGE_PROJECT_SETTINGS,
        ProjectPermission.MANAGE_PROJECT_MEMBERSHIPS,
        ProjectPermission.PUBLISH_DASHBOARD,
    }
    for perm in allowed:
        assert evaluate_project_permission(ctx, perm).allowed is True
    for perm in denied:
        decision = evaluate_project_permission(ctx, perm)
        assert decision.allowed is False
        with pytest.raises(ForbiddenError):
            require_project_permission(ctx, perm)


def test_project_viewer_permissions_and_denials() -> None:
    ctx = _make_project_context(project_role=ProjectRole.VIEWER)
    allowed = {
        ProjectPermission.VIEW_PROJECT,
        ProjectPermission.VIEW_PUBLISHED_DASHBOARD,
        ProjectPermission.APPLY_FILTERS,
        ProjectPermission.INSPECT_DATA,
        ProjectPermission.EXPORT_REPORT,
    }
    for perm in ProjectPermission:
        decision = evaluate_project_permission(ctx, perm)
        assert decision.allowed is (perm in allowed)


def test_workspace_owner_has_authority_without_project_membership() -> None:
    ctx = _make_project_context(
        workspace_role=WorkspaceRole.OWNER,
        project_role=None,
    )
    assert ctx.effective_project_role == ProjectRole.ADMIN
    for perm in ProjectPermission:
        assert evaluate_project_permission(ctx, perm).allowed is True


def test_workspace_member_without_project_membership_is_denied() -> None:
    ctx = _make_project_context(
        workspace_role=WorkspaceRole.MEMBER,
        project_role=None,
    )
    assert ctx.effective_project_role is None
    decision = evaluate_project_permission(ctx, ProjectPermission.VIEW_PROJECT)
    assert decision.allowed is False
    assert "not assigned" in decision.reason


def test_inactive_memberships_and_suspended_entities_are_denied() -> None:
    inactive_user = _make_project_context(
        user_status=UserStatus.SUSPENDED,
        project_role=ProjectRole.ADMIN,
    )
    assert (
        evaluate_project_permission(inactive_user, ProjectPermission.VIEW_PROJECT).allowed is False
    )

    suspended_ws_member = _make_project_context(
        workspace_role=WorkspaceRole.OWNER,
        ws_membership_status=MembershipStatus.SUSPENDED,
    )
    assert (
        evaluate_project_permission(suspended_ws_member, ProjectPermission.VIEW_PROJECT).allowed
        is False
    )

    suspended_proj_member = _make_project_context(
        project_role=ProjectRole.ADMIN,
        proj_membership_status=MembershipStatus.SUSPENDED,
    )
    assert (
        evaluate_project_permission(suspended_proj_member, ProjectPermission.VIEW_PROJECT).allowed
        is False
    )

    suspended_workspace = _make_project_context(
        workspace_role=WorkspaceRole.OWNER,
        workspace_status=WorkspaceStatus.SUSPENDED,
    )
    assert (
        evaluate_project_permission(suspended_workspace, ProjectPermission.VIEW_PROJECT).allowed
        is False
    )

    archived_project = _make_project_context(
        project_role=ProjectRole.ADMIN,
        project_status=ProjectStatus.ARCHIVED,
    )
    assert (
        evaluate_project_permission(archived_project, ProjectPermission.VIEW_PROJECT).allowed
        is True
    )
    assert (
        evaluate_project_permission(
            archived_project, ProjectPermission.MANAGE_PROJECT_SETTINGS
        ).allowed
        is True
    )
    assert (
        evaluate_project_permission(
            archived_project, ProjectPermission.MANAGE_PROJECT_MEMBERSHIPS
        ).allowed
        is False
    )


def test_workspace_permission_matrix() -> None:
    actor = _make_actor()
    ws = Workspace(id=uuid.uuid4(), name="W", slug="w", status=WorkspaceStatus.ACTIVE)

    owner_ctx = WorkspaceAccessContext(
        actor=actor,
        workspace=ws,
        workspace_membership=WorkspaceMembership(
            id=uuid.uuid4(),
            workspace_id=ws.id,
            user_id=actor.user_id,
            workspace_role=WorkspaceRole.OWNER,
            status=MembershipStatus.ACTIVE,
        ),
    )
    for perm in WorkspacePermission:
        assert evaluate_workspace_permission(owner_ctx, perm).allowed is True

    member_ctx = WorkspaceAccessContext(
        actor=actor,
        workspace=ws,
        workspace_membership=WorkspaceMembership(
            id=uuid.uuid4(),
            workspace_id=ws.id,
            user_id=actor.user_id,
            workspace_role=WorkspaceRole.MEMBER,
            status=MembershipStatus.ACTIVE,
        ),
    )
    assert (
        evaluate_workspace_permission(member_ctx, WorkspacePermission.VIEW_WORKSPACE).allowed
        is True
    )
    with pytest.raises(ForbiddenError):
        require_workspace_permission(member_ctx, WorkspacePermission.CREATE_PROJECT)
    with pytest.raises(ForbiddenError):
        require_workspace_permission(member_ctx, WorkspacePermission.MANAGE_WORKSPACE_MEMBERS)
