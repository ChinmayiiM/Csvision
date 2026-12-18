"""Integration tests for in-app notification workflows, RBAC, isolation, and worker CLI."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from app.api.deps import get_current_actor
from app.models.enums import (
    NotificationType,
    ProjectRole,
    UserStatus,
    WorkspaceRole,
)
from app.models.task import Task
from app.models.user import User
from app.services.permission_service import ActorIdentity
from app.services.task_reminder_service import TaskReminderService
from app.workers import task_reminders
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session


def _seed_user(
    db_session: Session,
    *,
    email: str,
    full_name: str,
    status: UserStatus = UserStatus.ACTIVE,
) -> User:
    user = User(email=email, full_name=full_name, status=status)
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _as_actor(client: TestClient, user: User) -> ActorIdentity:
    actor = ActorIdentity(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        status=user.status,
        auth_mode="development_fixed",
    )
    client.app.dependency_overrides[get_current_actor] = lambda: actor
    return actor


def _default_actor_user(client: TestClient, db_session: Session) -> User:
    client.app.dependency_overrides.clear()
    # Ensure dev identity user is provisioned by hitting /api/v1/workspaces
    res = client.get("/api/v1/workspaces")
    assert res.status_code == 200
    user = db_session.scalar(select(User).where(User.email == "dev.owner@test.analytics.local"))
    assert user is not None
    return user


def test_task_lifecycle_events_emit_notifications_and_enforce_inbox_security(
    client: TestClient,
    db_session: Session,
) -> None:
    dev_owner = _default_actor_user(client, db_session)

    # Setup workspace A and workspace B
    ws_a_res = client.post("/api/v1/workspaces", json={"name": "Notif Alpha"})
    assert ws_a_res.status_code == 201
    ws_a_id = ws_a_res.json()["id"]

    ws_b_res = client.post("/api/v1/workspaces", json={"name": "Notif Beta"})
    assert ws_b_res.status_code == 201
    ws_b_id = ws_b_res.json()["id"]

    proj_a_res = client.post(f"/api/v1/workspaces/{ws_a_id}/projects", json={"name": "Core Ops"})
    assert proj_a_res.status_code == 201
    proj_a_id = proj_a_res.json()["id"]

    analyst = _seed_user(db_session, email="bob.analyst@example.com", full_name="Bob Analyst")
    peer_editor = _seed_user(db_session, email="dana.peer@example.com", full_name="Dana Peer")
    proj_admin = _seed_user(db_session, email="lead.proj@example.com", full_name="Lead Admin")
    outsider = _seed_user(db_session, email="outsider.beta@example.com", full_name="Beta User")

    for member, ws_role in [
        (analyst, WorkspaceRole.MEMBER.value),
        (peer_editor, WorkspaceRole.MEMBER.value),
        (proj_admin, WorkspaceRole.MEMBER.value),
    ]:
        assert (
            client.post(
                f"/api/v1/workspaces/{ws_a_id}/members",
                json={
                    "email": member.email,
                    "full_name": member.full_name,
                    "workspace_role": ws_role,
                },
            ).status_code
            == 201
        )
    for member, proj_role in [
        (analyst, ProjectRole.EDITOR.value),
        (peer_editor, ProjectRole.EDITOR.value),
        (proj_admin, ProjectRole.ADMIN.value),
    ]:
        assert (
            client.post(
                f"/api/v1/projects/{proj_a_id}/members",
                json={"user_id": str(member.id), "role": proj_role},
            ).status_code
            == 201
        )
    assert (
        client.post(
            f"/api/v1/workspaces/{ws_b_id}/members",
            json={
                "email": outsider.email,
                "full_name": outsider.full_name,
                "workspace_role": "OWNER",
            },
        ).status_code
        == 201
    )

    # 1. Admin creates task assigned to Bob -> Bob gets TASK_ASSIGNED, Admin does not
    create_res = client.post(
        f"/api/v1/projects/{proj_a_id}/tasks",
        json={
            "title": "Verify Q4 Data Pipeline",
            "task_type": "GENERAL",
            "priority": "HIGH",
            "assignee_id": str(analyst.id),
        },
    )
    assert create_res.status_code == 201
    task_data = create_res.json()
    task_id = task_data["id"]

    # Dev owner did action -> owner inbox has 0 notifications for self-created task
    assert client.get("/api/v1/notifications/unread-count").json()["unread_count"] == 0

    _as_actor(client, analyst)
    bob_notifs = client.get("/api/v1/notifications").json()
    assert bob_notifs["meta"]["total"] == 1
    assert bob_notifs["unread_count"] == 1
    assert bob_notifs["items"][0]["notification_type"] == NotificationType.TASK_ASSIGNED.value
    assert bob_notifs["items"][0]["task_id"] == task_id

    # Cross-workspace denial & ownership checks: Outsider cannot see Bob's workspace A alerts
    _as_actor(client, outsider)
    assert client.get("/api/v1/notifications").json()["meta"]["total"] == 0
    assert client.get("/api/v1/notifications", params={"workspace_id": ws_a_id}).status_code == 403
    assert (
        client.post(f"/api/v1/notifications/{bob_notifs['items'][0]['id']}/read").status_code == 403
    )
    # Malformed or nonexistent notification UUID
    assert client.post(f"/api/v1/notifications/{uuid.uuid4()}/read").status_code == 404
    assert client.post("/api/v1/notifications/not-a-uuid/read").status_code == 422

    # 2. Lead Admin reassigns task Bob -> Dana: BOTH Dana (new assignee) and Bob (previous) notified
    _as_actor(client, proj_admin)
    reassign_res = client.patch(
        f"/api/v1/tasks/{task_id}/assign",
        json={"assignee_id": str(peer_editor.id), "note": "Transferring ownership"},
    )
    assert reassign_res.status_code == 200
    v_task = reassign_res.json()["version_number"]

    # 3. Lead Admin updates deadline -> Dana receives TASK_DEADLINE_CHANGED
    due_target = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    dl_res = client.patch(
        f"/api/v1/tasks/{task_id}/deadline",
        json={"due_at": due_target, "expected_version": v_task},
    )
    assert dl_res.status_code == 200
    v_task = dl_res.json()["version_number"]

    # 4. Dana starts work, posts comment (notifies Lead Admin & Dev Owner), submits for review
    _as_actor(client, peer_editor)
    start_res = client.patch(
        f"/api/v1/tasks/{task_id}/status",
        json={"status": "IN_PROGRESS", "expected_version": v_task},
    )
    assert start_res.status_code == 200
    v_task = start_res.json()["version_number"]

    comment_res = client.post(
        f"/api/v1/tasks/{task_id}/comments",
        json={"body": "Finished null check across 4 partitions."},
    )
    assert comment_res.status_code == 201

    submit_res = client.post(
        f"/api/v1/tasks/{task_id}/submit",
        json={"submission_note": "Ready for audit", "expected_version": v_task},
    )
    assert submit_res.status_code == 200
    v_task = submit_res.json()["version_number"]

    # Lead Admin (project ADMIN) & Dev Owner (workspace OWNER) get comment + submitted events
    _as_actor(client, proj_admin)
    lead_notifs = client.get("/api/v1/notifications").json()["items"]
    lead_types = [n["notification_type"] for n in lead_notifs]
    assert NotificationType.TASK_SUBMITTED.value in lead_types
    assert NotificationType.TASK_COMMENT_ADDED.value in lead_types

    # 5. Lead Admin rejects submission -> Dana receives TASK_REJECTED
    reject_res = client.post(
        f"/api/v1/tasks/{task_id}/reject",
        json={"rejection_reason": "Add row count reconciliation", "expected_version": v_task},
    )
    assert reject_res.status_code == 200
    v_task = reject_res.json()["version_number"]

    _as_actor(client, peer_editor)
    dana_notifs = client.get("/api/v1/notifications").json()["items"]
    dana_types = [n["notification_type"] for n in dana_notifs]
    assert NotificationType.TASK_REJECTED.value in dana_types

    # Dana resumes rework, resubmits; Lead Admin approves -> Dana receives TASK_APPROVED
    res_resume = client.patch(
        f"/api/v1/tasks/{task_id}/status",
        json={"status": "IN_PROGRESS", "expected_version": v_task},
    )
    assert res_resume.status_code == 200
    v_task = res_resume.json()["version_number"]
    res_resubmit = client.post(
        f"/api/v1/tasks/{task_id}/submit",
        json={"submission_note": "Reconciled", "expected_version": v_task},
    )
    assert res_resubmit.status_code == 200
    v_task = res_resubmit.json()["version_number"]

    _as_actor(client, proj_admin)
    approve_res = client.post(
        f"/api/v1/tasks/{task_id}/approve",
        json={"review_note": "Looks great", "expected_version": v_task},
    )
    assert approve_res.status_code == 200

    # Verify unread filtering, pagination, single mark read idempotency, and mark-all read
    _as_actor(client, peer_editor)
    all_page1 = client.get("/api/v1/notifications", params={"limit": 2, "offset": 0}).json()
    assert len(all_page1["items"]) == 2
    assert all_page1["meta"]["total"] >= 4
    first_notif_id = all_page1["items"][0]["id"]

    unread_res = client.get("/api/v1/notifications/unread").json()
    assert unread_res["unread_count"] == unread_res["meta"]["total"]

    read_one_1 = client.post(f"/api/v1/notifications/{first_notif_id}/read")
    assert read_one_1.status_code == 200
    assert read_one_1.json()["is_read"] is True
    first_read_at = read_one_1.json()["read_at"]
    assert first_read_at is not None

    # Idempotent repeat read
    read_one_2 = client.post(f"/api/v1/notifications/{first_notif_id}/read")
    assert read_one_2.status_code == 200
    assert read_one_2.json()["read_at"] == first_read_at

    # Filter by notification_type
    filtered_approved = client.get(
        "/api/v1/notifications",
        params={"notification_type": NotificationType.TASK_APPROVED.value},
    ).json()
    assert filtered_approved["meta"]["total"] == 1

    # Conflicting filter flags rejected cleanly
    assert (
        client.get(
            "/api/v1/notifications", params={"unread_only": "true", "is_read": "true"}
        ).status_code
        == 422
    )

    # Mark all remaining unread as read in workspace A
    mark_all = client.post("/api/v1/notifications/read-all", json={"workspace_id": ws_a_id})
    assert mark_all.status_code == 200
    assert mark_all.json()["marked_count"] >= 3
    assert client.get("/api/v1/notifications/unread-count").json()["unread_count"] == 0

    # 6. Admin creates/assigns, unassigns, and cancels tasks -> verify alerts
    _as_actor(client, dev_owner)
    second_task = client.post(
        f"/api/v1/workspaces/{ws_a_id}/tasks",
        json={
            "title": "Workspace General Audit",
            "task_type": "GENERAL",
            "priority": "MEDIUM",
            "assignee_id": str(analyst.id),
        },
    ).json()
    assert (
        client.patch(
            f"/api/v1/tasks/{second_task['id']}/assign",
            json={"assignee_id": None, "note": "Moving to queue"},
        ).status_code
        == 200
    )
    third_task = client.post(
        f"/api/v1/workspaces/{ws_a_id}/tasks",
        json={
            "title": "Obsolete Deliverable",
            "task_type": "GENERAL",
            "priority": "LOW",
            "assignee_id": str(analyst.id),
        },
    ).json()
    assert (
        client.post(
            f"/api/v1/tasks/{third_task['id']}/cancel",
            json={"reason": "Replaced by quarterly cycle"},
        ).status_code
        == 200
    )

    _as_actor(client, analyst)
    bob_notifs_after = client.get("/api/v1/notifications").json()["items"]
    bob_types = [n["notification_type"] for n in bob_notifs_after]
    assert NotificationType.TASK_UNASSIGNED.value in bob_types
    assert NotificationType.TASK_CANCELLED.value in bob_types
    assert NotificationType.TASK_REASSIGNED.value in bob_types


def test_task_reminder_cli_and_service_on_live_db(
    client: TestClient,
    db_session: Session,
    test_settings,
) -> None:
    dev_owner = _default_actor_user(client, db_session)
    ws_res = client.post("/api/v1/workspaces", json={"name": "Reminder Org"})
    ws_id = ws_res.json()["id"]

    # Create overdue task assigned to dev_owner directly so reminder emits into dev_owner inbox
    overdue_task = Task(
        workspace_id=uuid.UUID(ws_id),
        title="Overdue CLI Task",
        due_at=datetime.now(UTC) - timedelta(hours=4),
        assignee_id=dev_owner.id,
        created_by=dev_owner.id,
    )
    db_session.add(overdue_task)
    db_session.commit()

    summary = TaskReminderService.run_reminder_cycle(db_session, upcoming_windows_hours=[24])
    assert summary["overdue_created"] == 1

    # CLI run_once against SQLite works cleanly too (zero duplicate on rerun)
    cli_summary = task_reminders.run_once(settings=test_settings, upcoming_windows_hours=[24])
    assert cli_summary["overdue_created"] == 0
    assert cli_summary["duplicates_skipped"] == 1

    res = client.get(
        "/api/v1/notifications",
        params={"notification_type": NotificationType.TASK_OVERDUE.value},
    )
    assert res.status_code == 200
    assert res.json()["meta"]["total"] == 1
