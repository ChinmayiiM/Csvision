"""Integration tests for RBAC enforcement, cross-tenant IDOR protection, and dev identity."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager

import pytest
from app.api.deps import get_current_actor
from app.core.config import Settings
from app.core.exceptions import ConfigurationError
from app.core.identity import resolve_development_actor
from app.db.base import Base
from app.main import create_app
from app.models.enums import UserStatus
from app.repositories.user_repository import UserRepository
from app.services.permission_service import ActorIdentity
from fastapi.testclient import TestClient


@contextmanager
def _as_user(app, email: str) -> Generator[TestClient, None, None]:
    with app.state.session_factory() as db:
        user = UserRepository.get_by_email(db, email)
        assert user is not None
        actor = ActorIdentity(
            user_id=user.id,
            email=user.email,
            full_name=user.full_name,
            status=user.status,
            auth_mode="development_fixed",
        )
    previous = app.dependency_overrides.get(get_current_actor)
    app.dependency_overrides[get_current_actor] = lambda: actor
    try:
        with TestClient(app) as client:
            yield client
    finally:
        if previous is None:
            app.dependency_overrides.pop(get_current_actor, None)
        else:
            app.dependency_overrides[get_current_actor] = previous


def test_cross_workspace_and_role_isolation_end_to_end(test_settings: Settings) -> None:
    app = create_app(settings_override=test_settings)
    Base.metadata.create_all(bind=app.state.engine)
    try:
        with TestClient(app) as owner_client:
            ws_a = owner_client.post("/api/v1/workspaces", json={"name": "Tenant A"}).json()
            ws_b = owner_client.post("/api/v1/workspaces", json={"name": "Tenant B"}).json()

            admin_u = owner_client.post(
                f"/api/v1/workspaces/{ws_a['id']}/members",
                json={"email": "padmin@tenanta.com", "full_name": "Proj Admin"},
            ).json()
            editor_u = owner_client.post(
                f"/api/v1/workspaces/{ws_a['id']}/members",
                json={"email": "peditor@tenanta.com", "full_name": "Proj Editor"},
            ).json()
            viewer_u = owner_client.post(
                f"/api/v1/workspaces/{ws_a['id']}/members",
                json={"email": "pviewer@tenanta.com", "full_name": "Proj Viewer"},
            ).json()
            unassigned_u = owner_client.post(
                f"/api/v1/workspaces/{ws_a['id']}/members",
                json={"email": "unassigned@tenanta.com", "full_name": "Unassigned Member"},
            ).json()
            outsider_u = owner_client.post(
                f"/api/v1/workspaces/{ws_b['id']}/members",
                json={"email": "outsider@tenantb.com", "full_name": "Tenant B User"},
            ).json()

            proj_a1 = owner_client.post(
                f"/api/v1/workspaces/{ws_a['id']}/projects",
                json={"name": "Secret A1"},
            ).json()
            proj_a2 = owner_client.post(
                f"/api/v1/workspaces/{ws_a['id']}/projects",
                json={"name": "Secret A2"},
            ).json()
            proj_b1 = owner_client.post(
                f"/api/v1/workspaces/{ws_b['id']}/projects",
                json={"name": "Tenant B Project"},
            ).json()

            owner_client.post(
                f"/api/v1/projects/{proj_a1['id']}/members",
                json={"user_id": admin_u["user_id"], "role": "ADMIN"},
            )
            owner_client.post(
                f"/api/v1/projects/{proj_a1['id']}/members",
                json={"user_id": editor_u["user_id"], "role": "EDITOR"},
            )
            owner_client.post(
                f"/api/v1/projects/{proj_a1['id']}/members",
                json={"user_id": viewer_u["user_id"], "role": "VIEWER"},
            )

        # Unassigned workspace MEMBER does not get automatic project access
        with _as_user(app, "unassigned@tenanta.com") as unassigned_client:
            listed = unassigned_client.get(f"/api/v1/workspaces/{ws_a['id']}/projects").json()
            assert listed["meta"]["total"] == 0
            assert unassigned_client.get(f"/api/v1/projects/{proj_a1['id']}").status_code == 403
            # Cannot access Tenant B at all
            assert unassigned_client.get(f"/api/v1/workspaces/{ws_b['id']}").status_code == 403
            assert unassigned_client.get(f"/api/v1/projects/{proj_b1['id']}").status_code == 403

        # VIEWER can read project & members, cannot edit settings or manage members
        with _as_user(app, "pviewer@tenanta.com") as viewer_client:
            assert viewer_client.get(f"/api/v1/projects/{proj_a1['id']}").status_code == 200
            assert viewer_client.get(f"/api/v1/projects/{proj_a1['id']}/members").status_code == 200
            assert viewer_client.get(f"/api/v1/projects/{proj_a2['id']}").status_code == 403
            assert (
                viewer_client.patch(
                    f"/api/v1/projects/{proj_a1['id']}", json={"name": "Viewer Hack"}
                ).status_code
                == 403
            )
            assert (
                viewer_client.post(
                    f"/api/v1/projects/{proj_a1['id']}/members",
                    json={"user_id": unassigned_u["user_id"], "role": "VIEWER"},
                ).status_code
                == 403
            )

        # EDITOR cannot manage project settings, archive project, or manage project memberships
        with _as_user(app, "peditor@tenanta.com") as editor_client:
            assert editor_client.get(f"/api/v1/projects/{proj_a1['id']}").status_code == 200
            assert (
                editor_client.patch(
                    f"/api/v1/projects/{proj_a1['id']}", json={"name": "Editor Rename"}
                ).status_code
                == 403
            )
            assert editor_client.delete(f"/api/v1/projects/{proj_a1['id']}").status_code == 403
            assert (
                editor_client.post(
                    f"/api/v1/projects/{proj_a1['id']}/members",
                    json={"user_id": unassigned_u["user_id"], "role": "VIEWER"},
                ).status_code
                == 403
            )
            assert (
                editor_client.patch(
                    f"/api/v1/projects/{proj_a1['id']}/members/{viewer_u['user_id']}",
                    json={"role": "ADMIN"},
                ).status_code
                == 403
            )

        # Project ADMIN can update project settings and manage members, but not Tenant B or A2
        with _as_user(app, "padmin@tenanta.com") as admin_client:
            assert (
                admin_client.patch(
                    f"/api/v1/projects/{proj_a1['id']}", json={"name": "Updated by Admin"}
                ).status_code
                == 200
            )
            assert (
                admin_client.post(
                    f"/api/v1/projects/{proj_a1['id']}/members",
                    json={"user_id": unassigned_u["user_id"], "role": "VIEWER"},
                ).status_code
                == 201
            )
            assert admin_client.get(f"/api/v1/projects/{proj_a2['id']}").status_code == 403
            assert admin_client.get(f"/api/v1/projects/{proj_b1['id']}").status_code == 403

        # Tenant B user cannot access Tenant A workspaces or projects (IDOR protection)
        with _as_user(app, "outsider@tenantb.com") as outsider_client:
            ws_list = outsider_client.get("/api/v1/workspaces").json()
            assert [w["id"] for w in ws_list["items"]] == [ws_b["id"]]
            assert outsider_client.get(f"/api/v1/workspaces/{ws_a['id']}").status_code == 403
            assert outsider_client.get(f"/api/v1/projects/{proj_a1['id']}").status_code == 403
            assert outsider_u["workspace_id"] == ws_b["id"]
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(bind=app.state.engine)
        app.state.engine.dispose()


def test_development_identity_ignores_spoofed_headers_and_rejects_disabled_or_prod(
    test_settings: Settings,
) -> None:
    app = create_app(settings_override=test_settings)
    Base.metadata.create_all(bind=app.state.engine)
    try:
        with TestClient(app) as c:
            # Spoofed identity headers and ownership payload fields are completely ignored
            ws_res = c.post(
                "/api/v1/workspaces",
                headers={
                    "X-User-ID": "00000000-0000-0000-0000-000000000999",
                    "X-Actor-Email": "attacker@evil.com",
                },
                json={
                    "name": "Dev Identity Workspace",
                    "owner_id": "00000000-0000-0000-0000-000000000999",
                },
            )
            assert ws_res.status_code == 201
            ws_id = ws_res.json()["id"]
            members = c.get(f"/api/v1/workspaces/{ws_id}/members").json()["items"]
            assert len(members) == 1
            assert members[0]["email"] == test_settings.DEV_IDENTITY_EMAIL
    finally:
        Base.metadata.drop_all(bind=app.state.engine)
        app.state.engine.dispose()

    # Disabled development identity must refuse access with 401
    disabled_settings = test_settings.model_copy(update={"DEV_IDENTITY_ENABLED": False})
    disabled_app = create_app(settings_override=disabled_settings)
    Base.metadata.create_all(bind=disabled_app.state.engine)
    try:
        with TestClient(disabled_app) as disabled_client:
            res = disabled_client.get("/api/v1/workspaces")
            assert res.status_code == 401
            assert res.json()["error"]["code"] == "AUTHENTICATION_REQUIRED"
    finally:
        Base.metadata.drop_all(bind=disabled_app.state.engine)
        disabled_app.state.engine.dispose()

    # Production environment refuses unauthenticated workspace access (401)
    prod_settings = Settings(
        _env_file=None,
        APP_ENV="production",
        DEBUG=False,
        DATABASE_URL="postgresql+psycopg2://localhost:5432/analytics_platform",
        ALLOWED_ORIGINS=["https://app.example.com"],
        AUTH_JWT_SECRET_KEY="prod-test-signing-material-0123456789abcdef01234",
        AUTH_COOKIE_SECURE=True,
        DEV_IDENTITY_ENABLED=False,
    )
    prod_app = create_app(settings_override=prod_settings)
    with TestClient(prod_app) as prod_client:
        prod_res = prod_client.get("/api/v1/workspaces")
        assert prod_res.status_code == 401
        assert prod_res.json()["error"]["code"] == "AUTHENTICATION_REQUIRED"
    prod_app.state.engine.dispose()

    # Development environment refuses unauthenticated workspace access (401)
    dev_settings = Settings(
        _env_file=None,
        APP_ENV="development",
        DEBUG=False,
        DATABASE_URL=test_settings.DATABASE_URL,
        AUTH_JWT_SECRET_KEY="dev-test-signing-key-minimum-48-characters-long!!",
        DEV_IDENTITY_ENABLED=False,
    )
    dev_app = create_app(settings_override=dev_settings)
    with TestClient(dev_app) as dev_client:
        dev_res = dev_client.get("/api/v1/workspaces")
        assert dev_res.status_code == 401
        assert dev_res.json()["error"]["code"] == "AUTHENTICATION_REQUIRED"
    dev_app.state.engine.dispose()

    # Direct bypass attempt in production or development raises ConfigurationError
    bypassed_settings = test_settings.model_copy(
        update={"APP_ENV": "production", "DEV_IDENTITY_ENABLED": True}
    )
    with pytest.raises(ConfigurationError):
        resolve_development_actor(None, bypassed_settings)  # type: ignore[arg-type]

    bypassed_dev_settings = test_settings.model_copy(
        update={"APP_ENV": "development", "DEV_IDENTITY_ENABLED": True}
    )
    with pytest.raises(ConfigurationError):
        resolve_development_actor(None, bypassed_dev_settings)  # type: ignore[arg-type]


def test_suspended_user_identity_rejected(test_settings: Settings) -> None:
    app = create_app(settings_override=test_settings)
    Base.metadata.create_all(bind=app.state.engine)
    try:
        with TestClient(app) as c:
            ws = c.post("/api/v1/workspaces", json={"name": "Suspend Test"}).json()
            c.post(
                f"/api/v1/workspaces/{ws['id']}/members",
                json={"email": "suspended.actor@example.com", "full_name": "Suspended Actor"},
            )
        with app.state.session_factory() as db:
            user = UserRepository.get_by_email(db, "suspended.actor@example.com")
            assert user is not None
            user.status = UserStatus.SUSPENDED
            db.commit()
        with _as_user(app, "suspended.actor@example.com") as suspended_client:
            res = suspended_client.get(f"/api/v1/workspaces/{ws['id']}")
            assert res.status_code == 403
    finally:
        app.dependency_overrides.clear()
        Base.metadata.drop_all(bind=app.state.engine)
        app.state.engine.dispose()
