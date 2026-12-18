"""Integration tests for Team & Task Management REST APIs, analytics linkage, and RBAC."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

from app.api.deps import get_current_actor
from app.models.enums import ProjectRole, UserStatus, WorkspaceRole
from app.models.user import User
from app.services.permission_service import ActorIdentity
from fastapi.testclient import TestClient
from sqlalchemy import event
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


def _as_actor(client: TestClient, user: User):
    actor = ActorIdentity(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        status=user.status,
        auth_mode="development_fixed",
    )
    client.app.dependency_overrides[get_current_actor] = lambda: actor
    return actor


def _setup_workspace_project_and_resources(client: TestClient, db_session: Session):
    # Create workspace and project with default development actor (OWNER / ADMIN)
    ws_res = client.post(
        "/api/v1/workspaces",
        json={"name": "Task Platform Org", "description": "Org for task integration tests"},
    )
    assert ws_res.status_code == 201
    ws_id = ws_res.json()["id"]

    proj_res = client.post(
        f"/api/v1/workspaces/{ws_id}/projects",
        json={"name": "Revenue Insights", "description": "Primary analytics project"},
    )
    assert proj_res.status_code == 201
    project_id = proj_res.json()["id"]

    # Seed employees
    admin_user = _seed_user(db_session, email="lead.admin@example.com", full_name="Lead Admin")
    editor_user = _seed_user(
        db_session, email="analyst.editor@example.com", full_name="Data Analyst"
    )
    viewer_user = _seed_user(
        db_session, email="reviewer.viewer@example.com", full_name="Junior Viewer"
    )
    ws_only_member = _seed_user(
        db_session, email="ws.only@example.com", full_name="Workspace Only Member"
    )
    suspended_user = _seed_user(
        db_session,
        email="inactive.user@example.com",
        full_name="Inactive User",
        status=UserStatus.SUSPENDED,
    )

    for u, ws_role in [
        (admin_user, WorkspaceRole.MEMBER.value),
        (editor_user, WorkspaceRole.MEMBER.value),
        (viewer_user, WorkspaceRole.MEMBER.value),
        (ws_only_member, WorkspaceRole.MEMBER.value),
    ]:
        r = client.post(
            f"/api/v1/workspaces/{ws_id}/members",
            json={"email": u.email, "full_name": u.full_name, "workspace_role": ws_role},
        )
        assert r.status_code == 201

    for u, proj_role in [
        (admin_user, ProjectRole.ADMIN.value),
        (editor_user, ProjectRole.EDITOR.value),
        (viewer_user, ProjectRole.VIEWER.value),
    ]:
        r = client.post(
            f"/api/v1/projects/{project_id}/members",
            json={"user_id": str(u.id), "role": proj_role},
        )
        assert r.status_code == 201

    # Upload real CSV dataset to get Dataset + DatasetVersion
    csv_bytes = b"region,amount,units\nNorth,120.5,4\nSouth,89.0,2\n"
    upload_res = client.post(
        f"/api/v1/projects/{project_id}/datasets/upload",
        data={"name": "Regional Metrics", "description": "Source CSV"},
        files={"file": ("metrics.csv", csv_bytes, "text/csv")},
    )
    assert upload_res.status_code == 201
    upload_body = upload_res.json()
    dataset_id = upload_body["dataset"]["id"]
    version_id = upload_body["version"]["id"]

    # Create a Dashboard & Export Job for DASHBOARD and REPORT resource links
    dash_res = client.post(
        f"/api/v1/projects/{project_id}/dashboards",
        json={"name": "Exec KPI Board", "description": "Dashboard linked to task"},
    )
    assert dash_res.status_code == 201
    dashboard_id = dash_res.json()["id"]

    export_res = client.post(
        f"/api/v1/datasets/{dataset_id}/exports",
        json={
            "version_id": version_id,
            "export_scope": "dataset_rows",
            "export_format": "csv",
            "report_title": "Regional Export",
        },
    )
    assert export_res.status_code == 201
    export_id = export_res.json()["id"]

    # Secondary isolated workspace/project for cross-tenant tests
    other_ws_res = client.post("/api/v1/workspaces", json={"name": "Other Tenant Org"})
    assert other_ws_res.status_code == 201
    other_ws_id = other_ws_res.json()["id"]
    other_proj_res = client.post(
        f"/api/v1/workspaces/{other_ws_id}/projects",
        json={"name": "Other Project"},
    )
    assert other_proj_res.status_code == 201
    other_project_id = other_proj_res.json()["id"]

    return {
        "ws_id": ws_id,
        "project_id": project_id,
        "other_ws_id": other_ws_id,
        "other_project_id": other_project_id,
        "admin_user": admin_user,
        "editor_user": editor_user,
        "viewer_user": viewer_user,
        "ws_only_member": ws_only_member,
        "suspended_user": suspended_user,
        "dataset_id": dataset_id,
        "version_id": version_id,
        "dashboard_id": dashboard_id,
        "export_id": export_id,
    }


def test_task_lifecycle_api_end_to_end_and_rbac(
    client: TestClient,
    db_session: Session,
) -> None:
    try:
        ctx = _setup_workspace_project_and_resources(client, db_session)
        ws_id = ctx["ws_id"]
        project_id = ctx["project_id"]
        admin_user = ctx["admin_user"]
        editor_user = ctx["editor_user"]
        viewer_user = ctx["viewer_user"]
        ws_only_member = ctx["ws_only_member"]
        suspended_user = ctx["suspended_user"]

        # 1. Eligible members can be inspected via existing workspace & project member endpoints
        ws_members = client.get(f"/api/v1/workspaces/{ws_id}/members")
        assert ws_members.status_code == 200
        assert ws_members.json()["meta"]["total"] == 5

        proj_members = client.get(f"/api/v1/projects/{project_id}/members")
        assert proj_members.status_code == 200
        # Project creator (ADMIN) + lead admin + editor + viewer = 4 active members
        assert proj_members.json()["meta"]["total"] == 4

        # 2. Prevent assignment to inactive users or members lacking project membership
        bad_user_res = client.post(
            f"/api/v1/projects/{project_id}/tasks",
            json={
                "title": "Assign inactive user",
                "assignee_id": str(suspended_user.id),
            },
        )
        assert bad_user_res.status_code == 422

        not_proj_member_res = client.post(
            f"/api/v1/projects/{project_id}/tasks",
            json={
                "title": "Assign workspace-only member to project task",
                "assignee_id": str(ws_only_member.id),
            },
        )
        assert not_proj_member_res.status_code == 422

        # 3. General workspace-level task assigned to ws_only_member succeeds
        ws_task_res = client.post(
            f"/api/v1/workspaces/{ws_id}/tasks",
            json={
                "title": "Onboard quarterly governance policy",
                "task_type": "GENERAL",
                "priority": "MEDIUM",
                "assignee_id": str(ws_only_member.id),
            },
        )
        assert ws_task_res.status_code == 201
        ws_task = ws_task_res.json()
        assert ws_task["project_id"] is None
        assert ws_task["assignee_id"] == str(ws_only_member.id)

        # 4. Analytics tasks linked to all 4 resource types
        ist = timezone(timedelta(hours=5, minutes=30))
        future_due = (datetime.now(UTC) + timedelta(days=3)).astimezone(ist).isoformat()
        past_due = (datetime.now(UTC) - timedelta(hours=6)).isoformat()

        analytics_specs = [
            (
                "Validate schema quality",
                "DATASET",
                ctx["dataset_id"],
                editor_user.id,
                future_due,
                "HIGH",
            ),
            (
                "Compare baseline version",
                "DATASET_VERSION",
                ctx["version_id"],
                viewer_user.id,
                past_due,
                "URGENT",
            ),
            (
                "Audit KPI widgets",
                "DASHBOARD",
                ctx["dashboard_id"],
                editor_user.id,
                future_due,
                "MEDIUM",
            ),
            (
                "Verify CSV report values",
                "REPORT",
                ctx["export_id"],
                editor_user.id,
                None,
                "LOW",
            ),
        ]
        created_tasks = []
        for title, res_type, res_id, assignee_id, due_at, priority in analytics_specs:
            res = client.post(
                f"/api/v1/projects/{project_id}/tasks",
                json={
                    "title": title,
                    "description": f"Linked to {res_type}",
                    "task_type": "ANALYTICS",
                    "priority": priority,
                    "assignee_id": str(assignee_id),
                    "due_at": due_at,
                    "resource_type": res_type,
                    "resource_id": res_id,
                },
            )
            assert res.status_code == 201, res.text
            body = res.json()
            assert body["resource_type"] == res_type
            assert body["resource_id"] == res_id
            assert body["resource_metadata"]["resource_type"] == res_type
            created_tasks.append(body)

        dataset_task = created_tasks[0]
        overdue_task = created_tasks[1]
        assert overdue_task["is_overdue"] is True
        assert dataset_task["is_overdue"] is False

        # Cross-project resource binding attempt must fail cleanly
        cross_res = client.post(
            f"/api/v1/projects/{ctx['other_project_id']}/tasks",
            json={
                "title": "Cross tenant dataset probe",
                "task_type": "ANALYTICS",
                "priority": "HIGH",
                "resource_type": "DATASET",
                "resource_id": ctx["dataset_id"],
            },
        )
        assert cross_res.status_code == 404

        # 5. Admin edits: priority, deadline, reassign
        prio_res = client.patch(
            f"/api/v1/tasks/{dataset_task['id']}/priority",
            json={"priority": "URGENT"},
        )
        assert prio_res.status_code == 200
        assert prio_res.json()["priority"] == "URGENT"

        # Naive deadline must be rejected cleanly
        naive_res = client.patch(
            f"/api/v1/tasks/{dataset_task['id']}/deadline",
            json={"due_at": "2026-12-30T10:00:00"},
        )
        assert naive_res.status_code == 422

        new_due = (datetime.now(UTC) + timedelta(days=5)).isoformat()
        due_res = client.patch(
            f"/api/v1/tasks/{dataset_task['id']}/deadline",
            json={"due_at": new_due},
        )
        assert due_res.status_code == 200

        reassign_res = client.patch(
            f"/api/v1/tasks/{dataset_task['id']}/assign",
            json={"assignee_id": str(viewer_user.id), "note": "Handing off to viewer"},
        )
        assert reassign_res.status_code == 200
        assert reassign_res.json()["assignee_id"] == str(viewer_user.id)

        # Assign back to editor_user for main submission flow
        reassign_back = client.patch(
            f"/api/v1/tasks/{dataset_task['id']}/assign",
            json={"assignee_id": str(editor_user.id), "note": "Assigned back to analyst"},
        )
        assert reassign_back.status_code == 200

        # 6. Switch actor -> EDITOR (assigned to dataset_task)
        _as_actor(client, editor_user)

        # EDITOR cannot create, assign, cancel, or inspect workspace member queue of another member
        assert (
            client.post(
                f"/api/v1/projects/{project_id}/tasks",
                json={"title": "Unauthorized create"},
            ).status_code
            == 403
        )
        assert (
            client.patch(
                f"/api/v1/tasks/{dataset_task['id']}/assign",
                json={"assignee_id": str(viewer_user.id)},
            ).status_code
            == 403
        )
        assert (
            client.get(f"/api/v1/workspaces/{ws_id}/members/{viewer_user.id}/tasks").status_code
            == 403
        )

        # EDITOR cannot start someone else's task (overdue_task is assigned to viewer_user)
        assert (
            client.patch(
                f"/api/v1/tasks/{overdue_task['id']}/status",
                json={"status": "IN_PROGRESS"},
            ).status_code
            == 403
        )

        # EDITOR starts their own assigned task, posts comment with progress, and submits
        start_res = client.patch(
            f"/api/v1/tasks/{dataset_task['id']}/status",
            json={"status": "IN_PROGRESS", "progress_percent": 30, "note": "Profiling started"},
        )
        assert start_res.status_code == 200
        assert start_res.json()["status"] == "IN_PROGRESS"

        comment_res = client.post(
            f"/api/v1/tasks/{dataset_task['id']}/comments",
            json={"body": "Null rate below threshold, formatting clean.", "progress_percent": 75},
        )
        assert comment_res.status_code == 201
        comment_id = comment_res.json()["id"]

        edit_comment_res = client.patch(
            f"/api/v1/tasks/{dataset_task['id']}/comments/{comment_id}",
            json={"body": "Null rate below threshold (0.0%), formatting clean."},
        )
        assert edit_comment_res.status_code == 200
        assert edit_comment_res.json()["edited_at"] is not None

        submit_res = client.post(
            f"/api/v1/tasks/{dataset_task['id']}/submit",
            json={"submission_note": "Validation report attached", "progress_percent": 100},
        )
        assert submit_res.status_code == 200
        assert submit_res.json()["status"] == "SUBMITTED"

        # 7. Switch actor -> Project ADMIN (reviewer != assignee/submitter)
        _as_actor(client, admin_user)

        # Cannot edit employee's comment
        assert (
            client.patch(
                f"/api/v1/tasks/{dataset_task['id']}/comments/{comment_id}",
                json={"body": "Admin tamper attempt"},
            ).status_code
            == 403
        )

        # Reject without reason -> 422
        assert (
            client.post(
                f"/api/v1/tasks/{dataset_task['id']}/review",
                json={"decision": "REJECTED", "rejection_reason": ""},
            ).status_code
            == 422
        )

        # Reject with reason via /review
        reject_res = client.post(
            f"/api/v1/tasks/{dataset_task['id']}/review",
            json={
                "decision": "REJECTED",
                "rejection_reason": "Add south region row check.",
                "review_note": "One extra verification needed.",
            },
        )
        assert reject_res.status_code == 200
        assert reject_res.json()["status"] == "REJECTED"

        # EDITOR reworks -> resubmits -> ADMIN approves
        _as_actor(client, editor_user)
        rework_res = client.patch(
            f"/api/v1/tasks/{dataset_task['id']}/status",
            json={"status": "IN_PROGRESS", "progress_percent": 85},
        )
        assert rework_res.status_code == 200
        resubmit_res = client.post(
            f"/api/v1/tasks/{dataset_task['id']}/submit",
            json={"submission_note": "South region checked"},
        )
        assert resubmit_res.status_code == 200

        _as_actor(client, admin_user)
        approve_res = client.post(
            f"/api/v1/tasks/{dataset_task['id']}/approve",
            json={"review_note": "Verified and approved"},
        )
        assert approve_res.status_code == 200
        approved_body = approve_res.json()
        assert approved_body["status"] == "APPROVED"
        assert approved_body["is_active"] is False

        # Cancel overdue_task -> disappears from overdue endpoint
        overdue_before = client.get(f"/api/v1/projects/{project_id}/tasks/overdue")
        assert overdue_before.status_code == 200
        assert overdue_before.json()["meta"]["total"] == 1

        cancel_res = client.post(
            f"/api/v1/tasks/{overdue_task['id']}/cancel",
            json={"reason": "Replaced by automated check"},
        )
        assert cancel_res.status_code == 200
        assert cancel_res.json()["status"] == "CANCELLED"

        overdue_after = client.get(f"/api/v1/projects/{project_id}/tasks/overdue")
        assert overdue_after.status_code == 200
        assert overdue_after.json()["meta"]["total"] == 0

        # Filtering, member task lists, comments history, and activity history
        filtered_res = client.get(
            f"/api/v1/projects/{project_id}/tasks",
            params={"status": "APPROVED", "priority": "URGENT"},
        )
        assert filtered_res.status_code == 200
        assert filtered_res.json()["meta"]["total"] == 1

        member_tasks_res = client.get(
            f"/api/v1/projects/{project_id}/members/{editor_user.id}/tasks",
            params={"active_only": "true"},
        )
        assert member_tasks_res.status_code == 200
        # Dashboard and report tasks remain active for editor_user.
        assert member_tasks_res.json()["meta"]["total"] == 2

        # Cross-tenant project filter in workspace task list must fail
        cross_filter = client.get(
            f"/api/v1/workspaces/{ws_id}/tasks",
            params={"project_id": ctx["other_project_id"]},
        )
        assert cross_filter.status_code in {403, 404}

        comments_res = client.get(f"/api/v1/tasks/{dataset_task['id']}/comments")
        assert comments_res.status_code == 200
        assert comments_res.json()["meta"]["total"] == 1

        activity_res = client.get(
            f"/api/v1/tasks/{dataset_task['id']}/activity",
            params={"sort_order": "asc"},
        )
        assert activity_res.status_code == 200
        assert activity_res.json()["meta"]["total"] >= 10

        # Non-member isolation: ws_only_member cannot inspect project task detail
        _as_actor(client, ws_only_member)
        assert client.get(f"/api/v1/tasks/{dataset_task['id']}").status_code == 403
        # But ws_only_member CAN view their own workspace-level task
        assert client.get(f"/api/v1/tasks/{ws_task['id']}").status_code == 200
        # And ws_only_member listing workspace tasks sees only their assigned task
        ws_list_member = client.get(f"/api/v1/workspaces/{ws_id}/tasks")
        assert ws_list_member.status_code == 200
        assert ws_list_member.json()["meta"]["total"] == 1
        assert ws_list_member.json()["items"][0]["id"] == ws_task["id"]

        # OpenAPI documentation registers Task & Phase 11 Auth routes
        openapi = client.get("/api/v1/openapi.json").json()["paths"]
        assert "/api/v1/workspaces/{workspace_id}/tasks" in openapi
        assert "/api/v1/projects/{project_id}/tasks" in openapi
        assert "/api/v1/tasks/{task_id}" in openapi
        assert "/api/v1/tasks/{task_id}/review" in openapi
        assert "/api/v1/tasks/{task_id}/comments" in openapi
        assert "/api/v1/tasks/{task_id}/activity" in openapi
        assert "/api/v1/auth/login" in openapi
        assert "/api/v1/auth/me" in openapi
    finally:
        client.app.dependency_overrides.clear()


def test_self_review_blocked_and_admin_patch_on_terminal_task_rejected(
    client: TestClient,
    db_session: Session,
) -> None:
    try:
        ctx = _setup_workspace_project_and_resources(client, db_session)
        ws_id = ctx["ws_id"]
        project_id = ctx["project_id"]
        admin_user = ctx["admin_user"]

        # Workspace-level ANALYTICS task without project must fail validation
        bad_ws_analytics = client.post(
            f"/api/v1/workspaces/{ws_id}/tasks",
            json={
                "title": "Workspace analytics without project",
                "task_type": "ANALYTICS",
                "resource_type": "DATASET",
                "resource_id": ctx["dataset_id"],
            },
        )
        assert bad_ws_analytics.status_code == 422

        # Admin creates task assigned to admin_user; admin_user works & submits
        created = client.post(
            f"/api/v1/projects/{project_id}/tasks",
            json={
                "title": "Initial self-assigned check",
                "assignee_id": str(admin_user.id),
                "priority": "MEDIUM",
            },
        )
        assert created.status_code == 201
        task_id = created.json()["id"]

        # Admin PATCH updates title & description before completion
        patched = client.patch(
            f"/api/v1/tasks/{task_id}",
            json={"title": "Updated admin verification task", "priority": "HIGH"},
        )
        assert patched.status_code == 200
        assert patched.json()["title"] == "Updated admin verification task"
        assert patched.json()["priority"] == "HIGH"

        _as_actor(client, admin_user)
        assert (
            client.patch(
                f"/api/v1/tasks/{task_id}/status",
                json={"status": "IN_PROGRESS", "progress_percent": 40},
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/v1/tasks/{task_id}/submit",
                json={"submission_note": "Submitted by admin_user"},
            ).status_code
            == 200
        )

        # Self-approval and self-rejection must return 403 even for Project ADMIN
        assert (
            client.post(
                f"/api/v1/tasks/{task_id}/approve",
                json={"review_note": "Self approve attempt"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/tasks/{task_id}/reject",
                json={"rejection_reason": "Self reject attempt"},
            ).status_code
            == 403
        )
        assert (
            client.patch(
                f"/api/v1/tasks/{task_id}/status",
                json={"status": "APPROVED"},
            ).status_code
            == 403
        )

        # Different authorized user (workspace OWNER / project ADMIN) approves it
        client.app.dependency_overrides.clear()
        approved = client.post(
            f"/api/v1/tasks/{task_id}/approve",
            json={"review_note": "Approved by independent owner"},
        )
        assert approved.status_code == 200
        assert approved.json()["status"] == "APPROVED"

        # Terminal APPROVED task rejects edits, reassignment, priority/deadline changes, and cancel
        assert (
            client.patch(
                f"/api/v1/tasks/{task_id}",
                json={"title": "Mutate finalized"},
            ).status_code
            == 409
        )
        assert (
            client.patch(
                f"/api/v1/tasks/{task_id}/priority",
                json={"priority": "LOW"},
            ).status_code
            == 409
        )
        assert (
            client.post(
                f"/api/v1/tasks/{task_id}/cancel",
                json={"reason": "Too late"},
            ).status_code
            == 409
        )
    finally:
        client.app.dependency_overrides.clear()


def test_workload_summaries_filtering_concurrency_and_payload_forgery_protection(
    client: TestClient,
    db_session: Session,
) -> None:
    try:
        ctx = _setup_workspace_project_and_resources(client, db_session)
        ws_id = ctx["ws_id"]
        project_id = ctx["project_id"]
        other_ws_id = ctx["other_ws_id"]
        admin_user = ctx["admin_user"]
        editor_user = ctx["editor_user"]
        viewer_user = ctx["viewer_user"]
        ws_only_member = ctx["ws_only_member"]

        # Reject forged internal ownership fields cleanly via extra="forbid" -> 422
        forged_res = client.post(
            f"/api/v1/projects/{project_id}/tasks",
            json={
                "title": "Forged creator attempt",
                "created_by": str(editor_user.id),
                "assignee_id": str(editor_user.id),
            },
        )
        assert forged_res.status_code == 422

        now = datetime.now(UTC)
        # Workspace-level GENERAL task (ws_only_member)
        ws_task = client.post(
            f"/api/v1/workspaces/{ws_id}/tasks",
            json={
                "title": "Workspace compliance checklist",
                "priority": "MEDIUM",
                "assignee_id": str(ws_only_member.id),
                "due_at": (now + timedelta(hours=10)).isoformat(),
            },
        ).json()

        # Project tasks with varied priorities, creators, deadlines & progress
        t_high = client.post(
            f"/api/v1/projects/{project_id}/tasks",
            json={
                "title": "High analytics task",
                "task_type": "ANALYTICS",
                "priority": "HIGH",
                "assignee_id": str(editor_user.id),
                "due_at": (now - timedelta(hours=4)).isoformat(),
                "resource_type": "DATASET",
                "resource_id": ctx["dataset_id"],
            },
        ).json()
        t_urgent = client.post(
            f"/api/v1/projects/{project_id}/tasks",
            json={
                "title": "Urgent dashboard task",
                "task_type": "ANALYTICS",
                "priority": "URGENT",
                "assignee_id": str(editor_user.id),
                "due_at": (now + timedelta(hours=8)).isoformat(),
                "resource_type": "DASHBOARD",
                "resource_id": ctx["dashboard_id"],
            },
        ).json()
        t_unassigned = client.post(
            f"/api/v1/projects/{project_id}/tasks",
            json={
                "title": "Unassigned backlog item",
                "priority": "LOW",
            },
        ).json()

        # Switch to editor_user: move t_urgent -> IN_PROGRESS -> SUBMITTED -> approved by admin_user
        _as_actor(client, editor_user)
        assert (
            client.patch(
                f"/api/v1/tasks/{t_urgent['id']}/status",
                json={"status": "IN_PROGRESS", "progress_percent": 50},
            ).status_code
            == 200
        )
        sub_res = client.post(
            f"/api/v1/tasks/{t_urgent['id']}/submit",
            json={"submission_note": "Submitted dashboard review"},
        )
        assert sub_res.status_code == 200
        assert sub_res.json()["version_number"] == 3

        # Duplicate submit returns 409 conflict
        dup_sub_res = client.post(
            f"/api/v1/tasks/{t_urgent['id']}/submit",
            json={"submission_note": "Double submit"},
        )
        assert dup_sub_res.status_code == 409

        _as_actor(client, admin_user)
        approve_res = client.post(
            f"/api/v1/tasks/{t_urgent['id']}/approve",
            json={"review_note": "Approved cleanly", "expected_version": 3},
        )
        assert approve_res.status_code == 200
        assert approve_res.json()["version_number"] == 4

        # Duplicate approval fails with 409
        assert (
            client.post(
                f"/api/v1/tasks/{t_urgent['id']}/approve",
                json={"review_note": "Repeat approve"},
            ).status_code
            == 409
        )

        # Optimistic lock conflict on t_high
        client.app.dependency_overrides.clear()
        prio1 = client.patch(
            f"/api/v1/tasks/{t_high['id']}/priority",
            json={"priority": "URGENT", "expected_version": t_high["version_number"]},
        )
        assert prio1.status_code == 200
        assert prio1.json()["version_number"] == t_high["version_number"] + 1

        prio_stale = client.patch(
            f"/api/v1/tasks/{t_high['id']}/priority",
            json={"priority": "LOW", "expected_version": t_high["version_number"]},
        )
        assert prio_stale.status_code == 409
        assert prio_stale.json()["error"]["details"]["code"] == "OPTIMISTIC_LOCK_CONFLICT"

        # Cancel t_unassigned -> excluded from completion_percentage denominator
        cancel_res = client.post(
            f"/api/v1/tasks/{t_unassigned['id']}/cancel",
            json={"reason": "Not needed"},
        )
        assert cancel_res.status_code == 200

        # Filtering & sorting verification: created_by, due_soon_only, semantic priority/due_at
        sorted_prio = client.get(
            f"/api/v1/projects/{project_id}/tasks",
            params={"sort_by": "priority", "sort_order": "desc"},
        )
        assert sorted_prio.status_code == 200
        assert [item["priority"] for item in sorted_prio.json()["items"]] == [
            "URGENT",
            "URGENT",
            "LOW",
        ]

        due_sorted = client.get(
            f"/api/v1/projects/{project_id}/tasks",
            params={"sort_by": "due_at", "sort_order": "asc"},
        )
        assert due_sorted.status_code == 200
        # t_unassigned has null due_at and must sort last
        assert due_sorted.json()["items"][-1]["id"] == t_unassigned["id"]

        created_filter = client.get(
            f"/api/v1/workspaces/{ws_id}/tasks",
            params={
                "created_after": (now - timedelta(minutes=5)).isoformat(),
                "created_before": (now + timedelta(minutes=5)).isoformat(),
                "due_soon_only": "true",
                "due_soon_hours": 24,
            },
        )
        assert created_filter.status_code == 200
        assert [item["id"] for item in created_filter.json()["items"]] == [ws_task["id"]]

        # Reversed creation range rejected
        bad_range = client.get(
            f"/api/v1/workspaces/{ws_id}/tasks",
            params={
                "created_after": (now + timedelta(days=1)).isoformat(),
                "created_before": now.isoformat(),
            },
        )
        assert bad_range.status_code == 422

        # Summary & workload endpoints (OWNER / Project ADMIN)
        proj_summary = client.get(
            f"/api/v1/projects/{project_id}/tasks/summary",
            params={"due_soon_hours": 24},
        )
        assert proj_summary.status_code == 200
        ps = proj_summary.json()
        assert ps["total_tasks"] == 3
        assert ps["unassigned_tasks"] == 1
        assert ps["cancelled_tasks"] == 1
        assert ps["approved_tasks"] == 1
        assert ps["overdue_tasks"] == 1
        # Completion excludes 1 cancelled -> 1 / (3 - 1) = 50.0%
        assert ps["completion_percentage"] == 50.0

        proj_workload = client.get(
            f"/api/v1/projects/{project_id}/tasks/workload",
            params={"due_soon_hours": 24},
        )
        assert proj_workload.status_code == 200
        pw = proj_workload.json()
        assert pw["scope"] == "project"
        assert pw["meta"]["total"] == 4  # creator(OWNER) + admin + editor + viewer
        editor_row = next(row for row in pw["items"] if row["user_id"] == str(editor_user.id))
        assert editor_row["total_assigned_tasks"] == 2
        assert editor_row["approved_tasks"] == 1
        assert editor_row["overdue_tasks"] == 1
        assert editor_row["completion_percentage"] == 50.0

        ws_summary = client.get(
            f"/api/v1/workspaces/{ws_id}/tasks/summary",
            params={"due_soon_hours": 24},
        )
        assert ws_summary.status_code == 200
        wss = ws_summary.json()
        assert wss["scope"] == "workspace"
        assert wss["total_tasks"] == 4
        assert wss["due_soon_tasks"] == 1  # ws_task due in 10h

        ws_workload = client.get(
            f"/api/v1/workspaces/{ws_id}/tasks/workload",
            params={"due_soon_hours": 24},
        )
        assert ws_workload.status_code == 200
        assert ws_workload.json()["meta"]["total"] == 5

        member_workload = client.get(
            f"/api/v1/projects/{project_id}/members/{editor_user.id}/workload"
        )
        assert member_workload.status_code == 200
        assert member_workload.json()["user_id"] == str(editor_user.id)

        # Authorization & tenant isolation on workload/summary endpoints
        _as_actor(client, viewer_user)
        # Viewer may read project summary & own workload, but NOT other employees' workloads
        assert client.get(f"/api/v1/projects/{project_id}/tasks/summary").status_code == 200
        own_wl = client.get(f"/api/v1/projects/{project_id}/tasks/workload")
        assert own_wl.status_code == 200
        assert own_wl.json()["scope"] == "project_member_self"
        assert [i["user_id"] for i in own_wl.json()["items"]] == [str(viewer_user.id)]
        assert (
            client.get(
                f"/api/v1/projects/{project_id}/members/{editor_user.id}/workload"
            ).status_code
            == 403
        )
        assert (
            client.get(
                f"/api/v1/workspaces/{ws_id}/tasks/workload",
                params={"assignee_id": str(editor_user.id)},
            ).status_code
            == 403
        )
        # Viewer from workspace A denied on workspace B summary & workload
        assert client.get(f"/api/v1/workspaces/{other_ws_id}/tasks/summary").status_code == 403
        assert client.get(f"/api/v1/workspaces/{other_ws_id}/tasks/workload").status_code == 403

        # OpenAPI includes summary, workload & Phase 11 auth routes
        openapi = client.get("/api/v1/openapi.json").json()["paths"]
        assert "/api/v1/workspaces/{workspace_id}/tasks/summary" in openapi
        assert "/api/v1/workspaces/{workspace_id}/tasks/workload" in openapi
        assert "/api/v1/workspaces/{workspace_id}/members/{user_id}/workload" in openapi
        assert "/api/v1/projects/{project_id}/tasks/summary" in openapi
        assert "/api/v1/projects/{project_id}/tasks/workload" in openapi
        assert "/api/v1/projects/{project_id}/members/{user_id}/workload" in openapi
        assert "/api/v1/tasks/{task_id}/progress" in openapi
        assert "/api/v1/auth/login" in openapi
        assert "/api/v1/auth/refresh" in openapi
    finally:
        client.app.dependency_overrides.clear()


def test_phase3_progress_activity_immutability_and_security_oracle_guards(
    client: TestClient,
    db_session: Session,
) -> None:
    try:
        ctx = _setup_workspace_project_and_resources(client, db_session)
        ws_id = ctx["ws_id"]
        project_id = ctx["project_id"]
        admin_user = ctx["admin_user"]
        editor_user = ctx["editor_user"]
        viewer_user = ctx["viewer_user"]

        # Create project task assigned to editor_user
        created = client.post(
            f"/api/v1/projects/{project_id}/tasks",
            json={
                "title": "Progress and security verification task",
                "task_type": "ANALYTICS",
                "priority": "HIGH",
                "assignee_id": str(editor_user.id),
                "resource_type": "DATASET_VERSION",
                "resource_id": ctx["version_id"],
            },
        )
        assert created.status_code == 201
        task = created.json()
        task_id = task["id"]

        # Cannot update progress while PENDING
        _as_actor(client, editor_user)
        pending_prog = client.patch(
            f"/api/v1/tasks/{task_id}/progress",
            json={"progress_percent": 20},
        )
        assert pending_prog.status_code == 422

        # Start -> update progress -> verify version & no-op idempotency
        started = client.patch(
            f"/api/v1/tasks/{task_id}/status",
            json={"status": "IN_PROGRESS", "progress_percent": 15},
        )
        assert started.status_code == 200
        v2 = started.json()["version_number"]
        assert v2 == 2

        prog_ok = client.patch(
            f"/api/v1/tasks/{task_id}/progress",
            json={
                "progress_percent": 65,
                "note": "Schema and bounds verified",
                "expected_version": v2,
            },
        )
        assert prog_ok.status_code == 200
        assert prog_ok.json()["progress_percent"] == 65
        v3 = prog_ok.json()["version_number"]
        assert v3 == 3

        # Identical repeat progress with no note does not bump version or emit duplicate event
        prog_noop = client.patch(
            f"/api/v1/tasks/{task_id}/progress",
            json={"progress_percent": 65, "expected_version": v3},
        )
        assert prog_noop.status_code == 200
        assert prog_noop.json()["version_number"] == v3

        # Stale expected_version on progress fails cleanly with 409 OPTIMISTIC_LOCK_CONFLICT
        prog_stale = client.patch(
            f"/api/v1/tasks/{task_id}/progress",
            json={"progress_percent": 80, "expected_version": 1},
        )
        assert prog_stale.status_code == 409
        assert prog_stale.json()["error"]["details"]["code"] == "OPTIMISTIC_LOCK_CONFLICT"

        # Add comment for comment immutability check
        comment_res = client.post(
            f"/api/v1/tasks/{task_id}/comments",
            json={"body": "Ready for final checks"},
        )
        assert comment_res.status_code == 201
        comment_id = comment_res.json()["id"]

        # Oracle guard: viewer with bogus expected_version must receive 403, NEVER 409 version leak
        _as_actor(client, viewer_user)
        assert (
            client.patch(
                f"/api/v1/tasks/{task_id}/progress",
                json={"progress_percent": 99, "expected_version": 999},
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/tasks/{task_id}/approve",
                json={"review_note": "Probe", "expected_version": 999},
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/tasks/{task_id}/reject",
                json={"rejection_reason": "Oracle probe", "expected_version": 999},
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/tasks/{task_id}/cancel",
                json={"reason": "Oracle probe", "expected_version": 999},
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/tasks/{task_id}/submit",
                json={"submission_note": "Not assignee", "expected_version": 999},
            ).status_code
            == 403
        )

        # Immutable activity events and non-deletable comments reject mutation verbs (405)
        for method in ("post", "patch", "put", "delete"):
            res = getattr(client, method)(f"/api/v1/tasks/{task_id}/activity")
            assert res.status_code == 405
        assert client.delete(f"/api/v1/tasks/{task_id}/comments/{comment_id}").status_code == 405

        # Filter activity events by event_type=TASK_UPDATED -> exactly 1 event from /progress
        _as_actor(client, admin_user)
        filtered_act = client.get(
            f"/api/v1/tasks/{task_id}/activity",
            params={"event_type": "TASK_UPDATED"},
        )
        assert filtered_act.status_code == 200
        assert filtered_act.json()["meta"]["total"] == 1
        assert filtered_act.json()["items"][0]["details"]["progress_percent"] == {
            "from": 15,
            "to": 65,
        }

        # Archived dataset blocks new DATASET_VERSION task creation (409)
        client.app.dependency_overrides.clear()
        archive_res = client.post(
            f"/api/v1/datasets/{ctx['dataset_id']}/archive",
            json={"reason": "Retired dataset"},
        )
        assert archive_res.status_code == 200
        archived_ver_task = client.post(
            f"/api/v1/projects/{project_id}/tasks",
            json={
                "title": "Link retired version",
                "task_type": "ANALYTICS",
                "resource_type": "DATASET_VERSION",
                "resource_id": ctx["version_id"],
            },
        )
        assert archived_ver_task.status_code == 409

        # Workspace listing ignores project_id leakage when workspace member lacks project access
        assert (
            client.post(
                f"/api/v1/workspaces/{ws_id}/tasks",
                json={
                    "title": "Archived dataset version probe",
                    "project_id": project_id,
                    "task_type": "ANALYTICS",
                    "resource_type": "DATASET",
                    "resource_id": ctx["dataset_id"],
                },
            ).status_code
            == 409
        )
    finally:
        client.app.dependency_overrides.clear()


def test_phase3_workload_and_listing_queries_are_constant_without_n_plus_one(
    client: TestClient,
    db_session: Session,
) -> None:
    try:
        ctx = _setup_workspace_project_and_resources(client, db_session)
        ws_id = ctx["ws_id"]
        project_id = ctx["project_id"]

        # Seed 8 additional project employees and 16 tasks so N+1 loops would exceed bounds
        extra_users = []
        for idx in range(8):
            user = _seed_user(
                db_session,
                email=f"worker{idx}.perf@example.com",
                full_name=f"Worker Perf {idx}",
            )
            r_ws = client.post(
                f"/api/v1/workspaces/{ws_id}/members",
                json={
                    "email": user.email,
                    "full_name": user.full_name,
                    "workspace_role": WorkspaceRole.MEMBER.value,
                },
            )
            assert r_ws.status_code == 201
            r_proj = client.post(
                f"/api/v1/projects/{project_id}/members",
                json={"user_id": str(user.id), "role": ProjectRole.EDITOR.value},
            )
            assert r_proj.status_code == 201
            extra_users.append(user)

        for idx in range(16):
            assignee = extra_users[idx % len(extra_users)]
            t_res = client.post(
                f"/api/v1/projects/{project_id}/tasks",
                json={
                    "title": f"Bounded query task {idx}",
                    "priority": "MEDIUM",
                    "assignee_id": str(assignee.id),
                },
            )
            assert t_res.status_code == 201

        executed_sql: list[str] = []

        def _count_sql(conn, cursor, statement, parameters, context, executemany):
            executed_sql.append(statement)

        engine = db_session.get_bind()
        event.listen(engine, "before_cursor_execute", _count_sql)
        try:
            executed_sql.clear()
            wl_res = client.get(
                f"/api/v1/projects/{project_id}/tasks/workload",
                params={"limit": 50, "offset": 0},
            )
            assert wl_res.status_code == 200
            assert wl_res.json()["meta"]["total"] == 12  # 4 setup + 8 seeded
            assert len(executed_sql) <= 8

            executed_sql.clear()
            list_res = client.get(
                f"/api/v1/projects/{project_id}/tasks",
                params={"limit": 20, "offset": 0},
            )
            assert list_res.status_code == 200
            assert list_res.json()["meta"]["total"] == 16
            assert len(executed_sql) <= 10
        finally:
            event.remove(engine, "before_cursor_execute", _count_sql)
    finally:
        client.app.dependency_overrides.clear()
