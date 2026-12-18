"""Integration tests for POST /api/v1/notifications/send and dev-only demo seed."""

from __future__ import annotations

import uuid

from app.api.deps import get_current_actor
from app.core.config import Settings
from app.models.enums import (
    NotificationType,
    ProjectRole,
    UserStatus,
    WorkspaceRole,
)
from app.models.user import User
from app.services.demo_seed_service import (
    DEMO_PROJECT_SLUG,
    DEMO_WORKSPACE_SLUG,
    seed_demo_data_if_dev,
)
from app.services.permission_service import ActorIdentity
from app.services.security_service import verify_password
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session


def _seed_user(db_session: Session, *, email: str, full_name: str) -> User:
    user = User(email=email, full_name=full_name, status=UserStatus.ACTIVE)
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _as_actor(client: TestClient, user: User) -> None:
    actor = ActorIdentity(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        status=user.status,
        auth_mode="development_fixed",
    )
    client.app.dependency_overrides[get_current_actor] = lambda: actor


def test_send_custom_notification_rbac_and_validation(
    client: TestClient,
    db_session: Session,
) -> None:
    client.app.dependency_overrides.clear()
    assert client.get("/api/v1/workspaces").status_code == 200
    owner = db_session.scalar(select(User).where(User.email == "dev.owner@test.analytics.local"))
    assert owner is not None

    ws_res = client.post("/api/v1/workspaces", json={"name": "Custom Alerts WS"})
    assert ws_res.status_code == 201
    ws_id = ws_res.json()["id"]

    other_ws_res = client.post("/api/v1/workspaces", json={"name": "Isolated Other WS"})
    assert other_ws_res.status_code == 201
    other_ws_id = other_ws_res.json()["id"]

    proj_res = client.post(f"/api/v1/workspaces/{ws_id}/projects", json={"name": "Alerts Project"})
    assert proj_res.status_code == 201
    proj_id = proj_res.json()["id"]

    editor = _seed_user(db_session, email="editor.alert@example.com", full_name="Alice Editor")
    viewer = _seed_user(db_session, email="viewer.alert@example.com", full_name="Bob Viewer")
    outsider = _seed_user(db_session, email="outsider.alert@example.com", full_name="Eve Outsider")
    proj_admin = _seed_user(db_session, email="padmin.alert@example.com", full_name="Dan Admin")

    for member in (editor, viewer, proj_admin):
        res = client.post(
            f"/api/v1/workspaces/{ws_id}/members",
            json={"email": member.email, "full_name": member.full_name, "workspace_role": "MEMBER"},
        )
        assert res.status_code == 201

    assert (
        client.post(
            f"/api/v1/workspaces/{other_ws_id}/members",
            json={
                "email": outsider.email,
                "full_name": outsider.full_name,
                "workspace_role": "MEMBER",
            },
        ).status_code
        == 201
    )

    assert (
        client.post(
            f"/api/v1/projects/{proj_id}/members",
            json={"user_id": str(editor.id), "role": ProjectRole.EDITOR.value},
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"/api/v1/projects/{proj_id}/members",
            json={"user_id": str(viewer.id), "role": ProjectRole.VIEWER.value},
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"/api/v1/projects/{proj_id}/members",
            json={"user_id": str(proj_admin.id), "role": ProjectRole.ADMIN.value},
        ).status_code
        == 201
    )

    # Workspace OWNER can send custom alert to multiple members
    _as_actor(client, owner)
    send_res = client.post(
        "/api/v1/notifications/send",
        json={
            "workspace_id": ws_id,
            "project_id": proj_id,
            "recipient_user_ids": [str(editor.id), str(viewer.id)],
            "title": "Q1 CSV Refresh Complete",
            "message": "Please review the latest uploaded metrics before Friday.",
        },
    )
    assert send_res.status_code == 201
    payload = send_res.json()
    assert payload["sent_count"] == 2
    assert payload["notifications"][0]["notification_type"] == NotificationType.ADMIN_MESSAGE.value

    # Editor receives the notification in their inbox
    _as_actor(client, editor)
    inbox = client.get("/api/v1/notifications")
    assert inbox.status_code == 200
    assert inbox.json()["unread_count"] == 1
    assert inbox.json()["items"][0]["title"] == "Q1 CSV Refresh Complete"
    assert inbox.json()["items"][0]["notification_type"] == NotificationType.ADMIN_MESSAGE.value

    # Editor (non-admin) cannot send custom alerts
    denied = client.post(
        "/api/v1/notifications/send",
        json={
            "workspace_id": ws_id,
            "recipient_user_ids": [str(viewer.id)],
            "title": "Unauthorized",
            "message": "Should fail",
        },
    )
    assert denied.status_code == 403

    # Project ADMIN can send within their project
    _as_actor(client, proj_admin)
    padmin_send = client.post(
        "/api/v1/notifications/send",
        json={
            "workspace_id": ws_id,
            "project_id": proj_id,
            "recipient_user_ids": [str(editor.id)],
            "title": "Project Admin Reminder",
            "message": "Please finish cleaning the sales dataset.",
        },
    )
    assert padmin_send.status_code == 201
    assert padmin_send.json()["sent_count"] == 1

    # Workspace OWNER cannot target outsider from another workspace
    _as_actor(client, owner)
    cross_tenant = client.post(
        "/api/v1/notifications/send",
        json={
            "workspace_id": ws_id,
            "recipient_user_ids": [str(outsider.id)],
            "title": "Cross-Tenant",
            "message": "Should be rejected",
        },
    )
    assert cross_tenant.status_code == 422

    # Unknown recipient fails cleanly
    missing = client.post(
        "/api/v1/notifications/send",
        json={
            "workspace_id": ws_id,
            "recipient_user_ids": [str(uuid.uuid4())],
            "title": "Ghost",
            "message": "Should fail",
        },
    )
    assert missing.status_code == 422


def test_demo_seed_is_dev_only_and_idempotent(db_session: Session) -> None:
    test_settings = Settings(APP_ENV="test")
    assert seed_demo_data_if_dev(db_session, test_settings) is False

    dev_settings = Settings(APP_ENV="development", DEV_IDENTITY_ENABLED=False)
    assert seed_demo_data_if_dev(db_session, dev_settings) is True
    # Second execution must be completely idempotent
    assert seed_demo_data_if_dev(db_session, dev_settings) is True

    from app.models.project import Project
    from app.models.project_membership import ProjectMembership
    from app.models.workspace import Workspace
    from app.models.workspace_membership import WorkspaceMembership

    ws = db_session.scalar(select(Workspace).where(Workspace.slug == DEMO_WORKSPACE_SLUG))
    assert ws is not None
    proj = db_session.scalar(
        select(Project).where(Project.workspace_id == ws.id, Project.slug == DEMO_PROJECT_SLUG)
    )
    assert proj is not None

    expected = [
        ("admin@analytics.dev", "Admin@1234", WorkspaceRole.OWNER, ProjectRole.ADMIN),
        ("editor@analytics.dev", "Editor@1234", WorkspaceRole.MEMBER, ProjectRole.EDITOR),
        ("viewer@analytics.dev", "Viewer@1234", WorkspaceRole.MEMBER, ProjectRole.VIEWER),
    ]
    for email, pwd, ws_role, proj_role in expected:
        user = db_session.scalar(select(User).where(User.email == email))
        assert user is not None
        assert user.status == UserStatus.ACTIVE
        valid, _ = verify_password(pwd, user.password_hash)
        assert valid is True

        wm = db_session.scalar(
            select(WorkspaceMembership).where(
                WorkspaceMembership.workspace_id == ws.id,
                WorkspaceMembership.user_id == user.id,
            )
        )
        assert wm is not None and wm.workspace_role == ws_role

        pm = db_session.scalar(
            select(ProjectMembership).where(
                ProjectMembership.workspace_id == ws.id,
                ProjectMembership.project_id == proj.id,
                ProjectMembership.user_id == user.id,
            )
        )
        assert pm is not None and pm.role == proj_role
