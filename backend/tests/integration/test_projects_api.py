"""Integration tests for Project management, archival, filtering, and isolation APIs."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_project_lifecycle_archival_restore_and_slug_scoping(client: TestClient) -> None:
    ws1 = client.post("/api/v1/workspaces", json={"name": "WS One"}).json()
    ws2 = client.post("/api/v1/workspaces", json={"name": "WS Two"}).json()

    # Create project in WS One
    p1_res = client.post(
        f"/api/v1/workspaces/{ws1['id']}/projects",
        json={"name": "Customer Churn Study", "description": "Universal cohort tracking"},
    )
    assert p1_res.status_code == 201
    p1 = p1_res.json()
    assert p1["slug"] == "customer-churn-study"
    assert p1["status"] == "active"

    # Duplicate slug in same workspace rejected
    dup_res = client.post(
        f"/api/v1/workspaces/{ws1['id']}/projects",
        json={"name": "Duplicate", "slug": "customer-churn-study"},
    )
    assert dup_res.status_code == 409

    # Same slug allowed in a separate workspace
    p2_res = client.post(
        f"/api/v1/workspaces/{ws2['id']}/projects",
        json={"name": "Customer Churn Study", "slug": "customer-churn-study"},
    )
    assert p2_res.status_code == 201

    # Cross-workspace parameter mismatch rejected (IDOR guard)
    mismatch_res = client.get(f"/api/v1/projects/{p1['id']}?workspace_id={ws2['id']}")
    assert mismatch_res.status_code == 404

    # Create a second project in WS One for sorting/filtering
    client.post(
        f"/api/v1/workspaces/{ws1['id']}/projects",
        json={"name": "Alpha Operations"},
    )
    list_res = client.get(
        f"/api/v1/workspaces/{ws1['id']}/projects?sort_by=name&sort_order=asc&limit=1&offset=0"
    )
    assert list_res.status_code == 200
    assert list_res.json()["meta"]["total"] == 2
    assert list_res.json()["items"][0]["name"] == "Alpha Operations"

    # Archive project (soft delete)
    archive_res = client.delete(f"/api/v1/projects/{p1['id']}")
    assert archive_res.status_code == 200
    assert archive_res.json()["status"] == "archived"

    # Double archive rejected
    assert client.delete(f"/api/v1/projects/{p1['id']}").status_code == 409

    # Editing archived metadata blocked until restored
    blocked_edit = client.patch(
        f"/api/v1/projects/{p1['id']}",
        json={"name": "Renamed While Archived"},
    )
    assert blocked_edit.status_code == 409

    # Filter by archived status
    archived_list = client.get(f"/api/v1/workspaces/{ws1['id']}/projects?status=archived")
    assert archived_list.status_code == 200
    assert archived_list.json()["meta"]["total"] == 1

    # Restore and edit
    restore_res = client.patch(
        f"/api/v1/projects/{p1['id']}",
        json={"status": "active", "name": "Restored Cohort Study"},
    )
    assert restore_res.status_code == 200
    assert restore_res.json()["status"] == "active"
    assert restore_res.json()["name"] == "Restored Cohort Study"
