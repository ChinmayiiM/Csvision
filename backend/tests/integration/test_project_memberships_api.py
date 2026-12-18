"""Integration tests for Project Membership management and RBAC invariants."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_project_memberships_roles_multi_project_and_final_admin_protection(
    client: TestClient,
) -> None:
    ws = client.post("/api/v1/workspaces", json={"name": "Collab Workspace"}).json()
    ws_id = ws["id"]

    other_ws = client.post("/api/v1/workspaces", json={"name": "Other Workspace"}).json()
    outsider = client.post(
        f"/api/v1/workspaces/{other_ws['id']}/members",
        json={"email": "outsider@other.com", "full_name": "Outsider User"},
    ).json()

    analyst = client.post(
        f"/api/v1/workspaces/{ws_id}/members",
        json={"email": "analyst@collab.com", "full_name": "Analyst User"},
    ).json()
    lead = client.post(
        f"/api/v1/workspaces/{ws_id}/members",
        json={"email": "lead@collab.com", "full_name": "Lead User"},
    ).json()

    proj1 = client.post(f"/api/v1/workspaces/{ws_id}/projects", json={"name": "Project One"}).json()
    proj2 = client.post(f"/api/v1/workspaces/{ws_id}/projects", json={"name": "Project Two"}).json()

    # Outsider from another workspace cannot join project
    outsider_res = client.post(
        f"/api/v1/projects/{proj1['id']}/members",
        json={"user_id": outsider["user_id"], "role": "VIEWER"},
    )
    assert outsider_res.status_code == 403

    # Assign same workspace member with different roles across two projects
    p1_add = client.post(
        f"/api/v1/projects/{proj1['id']}/members",
        json={"user_id": analyst["user_id"], "role": "VIEWER"},
    )
    assert p1_add.status_code == 201
    assert p1_add.json()["role"] == "VIEWER"

    p2_add = client.post(
        f"/api/v1/projects/{proj2['id']}/members",
        json={"user_id": analyst["user_id"], "role": "ADMIN"},
    )
    assert p2_add.status_code == 201
    assert p2_add.json()["role"] == "ADMIN"

    # Duplicate project membership rejected
    dup_res = client.post(
        f"/api/v1/projects/{proj1['id']}/members",
        json={"user_id": analyst["user_id"], "role": "EDITOR"},
    )
    assert dup_res.status_code == 409

    # Role transitions: VIEWER -> EDITOR -> ADMIN
    to_editor = client.patch(
        f"/api/v1/projects/{proj1['id']}/members/{analyst['user_id']}",
        json={"role": "EDITOR"},
    )
    assert to_editor.status_code == 200
    assert to_editor.json()["role"] == "EDITOR"

    to_admin = client.patch(
        f"/api/v1/projects/{proj1['id']}/members/{analyst['user_id']}",
        json={"role": "ADMIN"},
    )
    assert to_admin.status_code == 200
    assert to_admin.json()["role"] == "ADMIN"

    # Assign lead as VIEWER and test removal
    client.post(
        f"/api/v1/projects/{proj1['id']}/members",
        json={"user_id": lead["user_id"], "role": "VIEWER"},
    )
    remove_lead = client.delete(f"/api/v1/projects/{proj1['id']}/members/{lead['user_id']}")
    assert remove_lead.status_code == 204

    # Find creator id and remove creator so analyst is sole active ADMIN on proj1
    members = client.get(f"/api/v1/projects/{proj1['id']}/members").json()["items"]
    creator_id = next(m["user_id"] for m in members if m["user_id"] != analyst["user_id"])
    assert client.delete(f"/api/v1/projects/{proj1['id']}/members/{creator_id}").status_code == 204

    # Final project administrator cannot be demoted, suspended, or removed
    assert (
        client.patch(
            f"/api/v1/projects/{proj1['id']}/members/{analyst['user_id']}",
            json={"role": "EDITOR"},
        ).status_code
        == 409
    )
    assert (
        client.patch(
            f"/api/v1/projects/{proj1['id']}/members/{analyst['user_id']}",
            json={"status": "suspended"},
        ).status_code
        == 409
    )
    assert (
        client.delete(f"/api/v1/projects/{proj1['id']}/members/{analyst['user_id']}").status_code
        == 409
    )
