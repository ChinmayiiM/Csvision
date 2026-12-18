"""Integration tests for Workspace and Workspace Membership APIs."""

from __future__ import annotations

from app.api.deps import get_current_actor
from app.core.config import Settings
from app.db.base import Base
from app.main import create_app
from app.models.enums import UserStatus
from app.repositories.user_repository import UserRepository
from app.services.permission_service import ActorIdentity
from fastapi.testclient import TestClient


def test_workspace_crud_and_duplicate_slug_rejection(client: TestClient) -> None:
    create_res = client.post(
        "/api/v1/workspaces",
        json={"name": "Acme Analytics", "description": "Primary tenant workspace"},
    )
    assert create_res.status_code == 201
    ws = create_res.json()
    assert ws["name"] == "Acme Analytics"
    assert ws["slug"] == "acme-analytics"
    assert ws["status"] == "active"

    # Duplicate slug rejected
    dup_res = client.post(
        "/api/v1/workspaces",
        json={"name": "Another Name", "slug": "acme-analytics"},
    )
    assert dup_res.status_code == 409
    assert dup_res.json()["error"]["code"] == "CONFLICT"

    # List workspaces returns only accessible workspace
    list_res = client.get("/api/v1/workspaces?search=acme")
    assert list_res.status_code == 200
    body = list_res.json()
    assert body["meta"]["total"] == 1
    assert body["items"][0]["id"] == ws["id"]

    # Get workspace
    get_res = client.get(f"/api/v1/workspaces/{ws['id']}")
    assert get_res.status_code == 200
    assert get_res.json()["slug"] == "acme-analytics"

    # Update workspace (including suspend -> active restore)
    suspend_res = client.patch(
        f"/api/v1/workspaces/{ws['id']}",
        json={"name": "Acme Corp", "description": None, "status": "suspended"},
    )
    assert suspend_res.status_code == 200
    assert suspend_res.json()["name"] == "Acme Corp"
    assert suspend_res.json()["description"] is None
    assert suspend_res.json()["status"] == "suspended"

    restore_res = client.patch(
        f"/api/v1/workspaces/{ws['id']}",
        json={"status": "active"},
    )
    assert restore_res.status_code == 200
    assert restore_res.json()["status"] == "active"


def test_workspace_membership_lifecycle_and_final_owner_protection(
    client: TestClient,
) -> None:
    ws = client.post("/api/v1/workspaces", json={"name": "Team Alpha"}).json()
    ws_id = ws["id"]

    # Creator is initial OWNER
    members_res = client.get(f"/api/v1/workspaces/{ws_id}/members")
    assert members_res.status_code == 200
    initial_members = members_res.json()["items"]
    assert len(initial_members) == 1
    owner_user_id = initial_members[0]["user_id"]
    assert initial_members[0]["workspace_role"] == "OWNER"

    # Cannot demote, suspend, or remove final active owner
    demote_res = client.patch(
        f"/api/v1/workspaces/{ws_id}/members/{owner_user_id}",
        json={"workspace_role": "MEMBER"},
    )
    assert demote_res.status_code == 409

    suspend_res = client.patch(
        f"/api/v1/workspaces/{ws_id}/members/{owner_user_id}",
        json={"status": "suspended"},
    )
    assert suspend_res.status_code == 409

    delete_res = client.delete(f"/api/v1/workspaces/{ws_id}/members/{owner_user_id}")
    assert delete_res.status_code == 409

    # Add second member
    add_res = client.post(
        f"/api/v1/workspaces/{ws_id}/members",
        json={
            "email": "Member.Two@Example.COM",
            "full_name": "Member Two",
            "workspace_role": "MEMBER",
        },
    )
    assert add_res.status_code == 201
    member_two = add_res.json()
    assert member_two["email"] == "member.two@example.com"
    assert member_two["workspace_role"] == "MEMBER"

    # Duplicate membership rejected
    dup_member_res = client.post(
        f"/api/v1/workspaces/{ws_id}/members",
        json={"email": "member.two@example.com", "workspace_role": "OWNER"},
    )
    assert dup_member_res.status_code == 409

    # Promote second member to OWNER, then demoting first owner succeeds
    promote_res = client.patch(
        f"/api/v1/workspaces/{ws_id}/members/{member_two['user_id']}",
        json={"workspace_role": "OWNER"},
    )
    assert promote_res.status_code == 200
    assert promote_res.json()["workspace_role"] == "OWNER"

    demote_first = client.patch(
        f"/api/v1/workspaces/{ws_id}/members/{owner_user_id}",
        json={"workspace_role": "MEMBER"},
    )
    assert demote_first.status_code == 200
    assert demote_first.json()["workspace_role"] == "MEMBER"


def test_removing_workspace_member_protects_sole_project_admin_and_cleans_memberships(
    test_settings: Settings,
) -> None:
    app = create_app(settings_override=test_settings)
    Base.metadata.create_all(bind=app.state.engine)
    try:
        with TestClient(app) as c:
            ws = c.post("/api/v1/workspaces", json={"name": "Cleanup WS"}).json()
            ws_id = ws["id"]

            m2 = c.post(
                f"/api/v1/workspaces/{ws_id}/members",
                json={"email": "projadmin@example.com", "full_name": "Proj Admin"},
            ).json()

            proj = c.post(
                f"/api/v1/workspaces/{ws_id}/projects",
                json={"name": "Critical Dataset Project"},
            ).json()
            proj_id = proj["id"]

            # Assign m2 as ADMIN, then remove original creator so m2 is sole active project ADMIN
            c.post(
                f"/api/v1/projects/{proj_id}/members",
                json={"user_id": m2["user_id"], "role": "ADMIN"},
            )
            ws_members = c.get(f"/api/v1/workspaces/{ws_id}/members").json()["items"]
            creator_id = next(m["user_id"] for m in ws_members if m["user_id"] != m2["user_id"])
            c.delete(f"/api/v1/projects/{proj_id}/members/{creator_id}")

            # Removing m2 from workspace must fail because m2 is sole active ADMIN of active proj
            blocked_del = c.delete(f"/api/v1/workspaces/{ws_id}/members/{m2['user_id']}")
            assert blocked_del.status_code == 409

            # Add creator back as ADMIN, then removing m2 from workspace succeeds & cleans project
            c.post(
                f"/api/v1/projects/{proj_id}/members",
                json={"user_id": creator_id, "role": "ADMIN"},
            )
            ok_del = c.delete(f"/api/v1/workspaces/{ws_id}/members/{m2['user_id']}")
            assert ok_del.status_code == 204

            proj_members = c.get(f"/api/v1/projects/{proj_id}/members").json()["items"]
            assert [m["user_id"] for m in proj_members] == [creator_id]
    finally:
        Base.metadata.drop_all(bind=app.state.engine)
        app.state.engine.dispose()


def test_non_owner_member_cannot_manage_workspace_or_members(test_settings: Settings) -> None:
    app = create_app(settings_override=test_settings)
    Base.metadata.create_all(bind=app.state.engine)
    try:
        with TestClient(app) as c:
            ws = c.post("/api/v1/workspaces", json={"name": "Owner Only"}).json()
            ws_id = ws["id"]
            member_res = c.post(
                f"/api/v1/workspaces/{ws_id}/members",
                json={"email": "regular@example.com", "full_name": "Regular Member"},
            ).json()

        with app.state.session_factory() as db:
            reg_user = UserRepository.get_by_email(db, "regular@example.com")
            assert reg_user is not None
            reg_actor = ActorIdentity(
                user_id=reg_user.id,
                email=reg_user.email,
                full_name=reg_user.full_name,
                status=UserStatus.ACTIVE,
                auth_mode="development_fixed",
            )

        app.dependency_overrides[get_current_actor] = lambda: reg_actor
        with TestClient(app) as member_client:
            assert member_client.get(f"/api/v1/workspaces/{ws_id}").status_code == 200
            assert (
                member_client.patch(
                    f"/api/v1/workspaces/{ws_id}", json={"name": "Hijacked"}
                ).status_code
                == 403
            )
            assert (
                member_client.post(
                    f"/api/v1/workspaces/{ws_id}/members",
                    json={"email": "x@example.com", "full_name": "Target User"},
                ).status_code
                == 403
            )
            assert (
                member_client.delete(
                    f"/api/v1/workspaces/{ws_id}/members/{member_res['user_id']}"
                ).status_code
                == 403
            )
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(bind=app.state.engine)
        app.state.engine.dispose()
