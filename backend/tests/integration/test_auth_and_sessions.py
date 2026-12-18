"""Comprehensive Phase 11 authentication, session security, and isolation tests."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from app.core.config import Settings
from app.core.exceptions import ValidationError as DomainValidationError
from app.core.logging import scrub_sensitive_text
from app.db.base import Base
from app.main import create_app
from app.models.auth import AuthOneTimeToken, AuthSession
from app.models.enums import AuthTokenPurpose, UserStatus
from app.repositories.user_repository import UserRepository
from app.services.auth_service import AuthService
from app.services.security_service import hash_token, validate_password_strength
from fastapi.testclient import TestClient
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import select

STRONG_PW_1 = "Analytics#Pass2026!"
STRONG_PW_2 = "Rotated#Strong2027!"


def _make_auth_app(test_settings: Settings, **overrides):
    settings = test_settings.model_copy(
        update={
            "DEV_IDENTITY_ENABLED": False,
            "AUTH_JWT_SECRET_KEY": "phase11-test-signing-material-0123456789abcdef0123",
            "AUTH_COOKIE_SECURE": False,
            **overrides,
        }
    )
    app = create_app(settings_override=settings)
    Base.metadata.create_all(bind=app.state.engine)
    return app, settings


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_config_rejects_dev_bypass_in_dev_staging_prod_and_weak_secrets() -> None:
    for env_name in ("development", "staging", "production"):
        with pytest.raises(PydanticValidationError):
            Settings(
                _env_file=None,
                APP_ENV=env_name,
                DEV_IDENTITY_ENABLED=True,
                DATABASE_URL="postgresql+psycopg2://localhost:5432/analytics_platform",
                AUTH_JWT_SECRET_KEY="a" * 48,
                AUTH_COOKIE_SECURE=True,
            )

    # Missing or weak JWT secret rejected in staging & production
    for env_name in ("staging", "production"):
        with pytest.raises(PydanticValidationError):
            Settings(
                _env_file=None,
                APP_ENV=env_name,
                DATABASE_URL="postgresql+psycopg2://localhost:5432/analytics_platform",
                AUTH_JWT_SECRET_KEY="short",
                AUTH_COOKIE_SECURE=True,
            )

    # Production requires secure cookie flag
    with pytest.raises(PydanticValidationError):
        Settings(
            _env_file=None,
            APP_ENV="production",
            DEBUG=False,
            DATABASE_URL="postgresql+psycopg2://localhost:5432/analytics_platform",
            ALLOWED_ORIGINS=["https://app.example.com"],
            AUTH_JWT_SECRET_KEY="z" * 48,
            AUTH_COOKIE_SECURE=False,
        )


def test_register_duplicate_email_weak_password_and_disabled_registration(
    test_settings: Settings,
) -> None:
    app, settings = _make_auth_app(test_settings)
    try:
        with TestClient(app) as c:
            status_res = c.get("/api/v1/auth/status")
            assert status_res.status_code == 200
            assert status_res.json()["bootstrap_required"] is True

            weak = c.post(
                "/api/v1/auth/register",
                json={"full_name": "Alice Smith", "email": "alice@example.com", "password": "weak"},
            )
            assert weak.status_code == 422

            ok = c.post(
                "/api/v1/auth/register",
                json={
                    "full_name": "Alice Smith",
                    "email": "  Alice@Example.COM ",
                    "password": STRONG_PW_1,
                },
            )
            assert ok.status_code == 201
            data = ok.json()
            assert data["account_activated"] is True
            assert data["user"]["email"] == "alice@example.com"
            assert data["session"]["access_token"]
            assert settings.AUTH_REFRESH_COOKIE_NAME in ok.cookies
            # Refresh token must NOT appear in JSON payload
            assert "refresh_token" not in json.dumps(data)

            dup = c.post(
                "/api/v1/auth/register",
                json={
                    "full_name": "Alice Duplicate",
                    "email": "alice@example.com",
                    "password": STRONG_PW_2,
                },
            )
            assert dup.status_code == 409

            # Password must be stored strictly as Argon2id hash
            with app.state.session_factory() as db:
                row = UserRepository.get_by_email(db, "alice@example.com")
                assert row is not None
                assert row.password_hash is not None
                assert row.password_hash.startswith("$argon2id$")
                assert STRONG_PW_1 not in row.password_hash
                # Refresh token hash must be SHA-256 (64 hex chars), never plaintext
                sess = db.scalar(select(AuthSession).where(AuthSession.user_id == row.id))
                assert sess is not None
                assert len(sess.refresh_token_hash) == 64
                assert sess.refresh_token_hash != ok.cookies[settings.AUTH_REFRESH_COOKIE_NAME]
    finally:
        app.state.engine.dispose()

    # Registration disabled mode
    app_closed, _ = _make_auth_app(test_settings, AUTH_SELF_REGISTRATION_ENABLED=False)
    try:
        with TestClient(app_closed) as c:
            res = c.post(
                "/api/v1/auth/register",
                json={
                    "full_name": "Blocked User",
                    "email": "blocked@example.com",
                    "password": STRONG_PW_1,
                },
            )
            assert res.status_code == 403
            assert res.json()["error"]["code"] == "REGISTRATION_DISABLED"
    finally:
        app_closed.state.engine.dispose()


def test_login_lockout_disabled_account_and_spoofed_headers(test_settings: Settings) -> None:
    app, settings = _make_auth_app(test_settings, AUTH_MAX_FAILED_LOGINS=3, AUTH_LOCKOUT_MINUTES=15)
    try:
        with TestClient(app) as c:
            reg = c.post(
                "/api/v1/auth/register",
                json={
                    "full_name": "Bob Analyst",
                    "email": "bob@example.com",
                    "password": STRONG_PW_1,
                },
            )
            assert reg.status_code == 201
            token = reg.json()["session"]["access_token"]

            # Unknown email returns generic 401
            unknown = c.post(
                "/api/v1/auth/login",
                json={"email": "nobody@example.com", "password": STRONG_PW_1},
            )
            assert unknown.status_code == 401
            assert unknown.json()["error"]["code"] == "INVALID_CREDENTIALS"

            # Malformed auth headers fail cleanly
            assert c.get("/api/v1/auth/me").status_code == 401
            assert (
                c.get("/api/v1/auth/me", headers={"Authorization": "Basic abc"}).status_code == 401
            )
            assert (
                c.get("/api/v1/auth/me", headers={"Authorization": "Bearer garbage"}).status_code
                == 401
            )

            # Spoofed X-User-ID cannot override authenticated JWT identity
            me = c.get(
                "/api/v1/auth/me",
                headers={
                    **_auth_header(token),
                    "X-User-ID": str(uuid.uuid4()),
                    "X-Actor-Email": "attacker@evil.com",
                },
            )
            assert me.status_code == 200
            assert me.json()["user"]["email"] == "bob@example.com"
            assert me.json()["auth_mode"] == "jwt"

            # Expired JWT token rejected with TOKEN_EXPIRED
            expired_jwt = jwt.encode(
                {
                    "sub": me.json()["user"]["id"],
                    "sid": me.json()["session_id"],
                    "jti": str(uuid.uuid4()),
                    "type": "access",
                    "iss": settings.AUTH_JWT_ISSUER,
                    "aud": settings.AUTH_JWT_AUDIENCE,
                    "iat": int((datetime.now(UTC) - timedelta(hours=2)).timestamp()),
                    "exp": int((datetime.now(UTC) - timedelta(hours=1)).timestamp()),
                },
                settings.AUTH_JWT_SECRET_KEY,
                algorithm=settings.AUTH_JWT_ALGORITHM,
            )
            exp_res = c.get("/api/v1/auth/me", headers=_auth_header(expired_jwt))
            assert exp_res.status_code == 401
            assert exp_res.json()["error"]["code"] == "TOKEN_EXPIRED"

            # Brute-force lockout after 3 failures
            for _ in range(3):
                bad = c.post(
                    "/api/v1/auth/login",
                    json={"email": "bob@example.com", "password": "WrongPassword!9"},
                )
                assert bad.status_code == 401
            locked = c.post(
                "/api/v1/auth/login",
                json={"email": "bob@example.com", "password": STRONG_PW_1},
            )
            assert locked.status_code == 403
            assert locked.json()["error"]["code"] == "ACCOUNT_LOCKED"

            # Clear lockout, disable account => login & existing token rejected
            with app.state.session_factory() as db:
                user = UserRepository.get_by_email(db, "bob@example.com")
                assert user is not None
                user.locked_until = None
                user.failed_login_attempts = 0
                user.status = UserStatus.SUSPENDED
                user.disabled_at = datetime.now(UTC)
                db.commit()

            dis_login = c.post(
                "/api/v1/auth/login",
                json={"email": "bob@example.com", "password": STRONG_PW_1},
            )
            assert dis_login.status_code == 403
            assert dis_login.json()["error"]["code"] == "ACCOUNT_DISABLED"

            dis_me = c.get("/api/v1/auth/me", headers=_auth_header(token))
            assert dis_me.status_code == 403
    finally:
        app.state.engine.dispose()


def test_refresh_rotation_reuse_detection_and_logout_revocation(
    test_settings: Settings,
) -> None:
    app, settings = _make_auth_app(test_settings)
    try:
        with TestClient(app) as c:
            reg = c.post(
                "/api/v1/auth/register",
                json={
                    "full_name": "Carol Ops",
                    "email": "carol@example.com",
                    "password": STRONG_PW_1,
                },
            )
            assert reg.status_code == 201
            refresh_1 = reg.cookies[settings.AUTH_REFRESH_COOKIE_NAME]
            access_1 = reg.json()["session"]["access_token"]

            # Rotate refresh_1 -> refresh_2
            r2 = c.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1})
            assert r2.status_code == 200
            refresh_2 = r2.cookies[settings.AUTH_REFRESH_COOKIE_NAME]
            access_2 = r2.json()["access_token"]
            assert refresh_2 != refresh_1

            # Replaying old rotated refresh_1 triggers family revocation!
            reuse = c.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1})
            assert reuse.status_code == 401
            assert reuse.json()["error"]["code"] == "REFRESH_TOKEN_REUSED"

            # Successor access_2 and refresh_2 are immediately invalidated too
            assert c.get("/api/v1/auth/me", headers=_auth_header(access_2)).status_code == 401
            assert (
                c.post("/api/v1/auth/refresh", json={"refresh_token": refresh_2}).status_code == 401
            )
            assert c.get("/api/v1/auth/me", headers=_auth_header(access_1)).status_code == 401

            # Fresh login + logout immediately revokes access token
            login_res = c.post(
                "/api/v1/auth/login",
                json={"email": "carol@example.com", "password": STRONG_PW_1},
            )
            assert login_res.status_code == 200
            fresh_access = login_res.json()["access_token"]
            assert c.get("/api/v1/auth/me", headers=_auth_header(fresh_access)).status_code == 200

            out = c.post("/api/v1/auth/logout", headers=_auth_header(fresh_access))
            assert out.status_code == 200
            assert c.get("/api/v1/auth/me", headers=_auth_header(fresh_access)).status_code == 401
    finally:
        app.state.engine.dispose()


def test_invitation_activation_and_multi_employee_isolation(test_settings: Settings) -> None:
    app, settings = _make_auth_app(test_settings)
    try:
        with TestClient(app) as owner_client:
            # Register Owner
            o_reg = owner_client.post(
                "/api/v1/auth/register",
                json={
                    "full_name": "Workspace Owner",
                    "email": "owner@company.com",
                    "password": STRONG_PW_1,
                },
            )
            owner_tok = o_reg.json()["session"]["access_token"]
            ws = owner_client.post(
                "/api/v1/workspaces",
                headers=_auth_header(owner_tok),
                json={"name": "Secure Co"},
            ).json()

            # Invite employee (response hides token; honest email_delivery.sent=False)
            inv_res = owner_client.post(
                "/api/v1/auth/invitations",
                headers=_auth_header(owner_tok),
                json={
                    "workspace_id": ws["id"],
                    "email": "employee@company.com",
                    "full_name": "Invited Employee",
                    "workspace_role": "MEMBER",
                },
            )
            assert inv_res.status_code == 201
            inv_body = inv_res.json()
            assert inv_body["email_delivery"]["sent"] is False
            assert inv_body["email_delivery"]["provider"] == "none"
            assert "token" not in json.dumps(inv_body).lower()

            # Generate known raw token via service for acceptance test
            with app.state.session_factory() as db:
                owner_user = UserRepository.get_by_email(db, "owner@company.com")
                assert owner_user is not None
                from app.services.permission_service import ActorIdentity

                owner_actor = ActorIdentity(
                    user_id=owner_user.id,
                    email=owner_user.email,
                    full_name=owner_user.full_name,
                    status=owner_user.status,
                    auth_mode="jwt",
                )
                _, _, _, raw_invite_token = AuthService.create_invitation(
                    db,
                    settings,
                    owner_actor,
                    workspace_id=uuid.UUID(ws["id"]),
                    email="employee@company.com",
                    full_name="Invited Employee",
                )

            # Accept invitation with strong password
            acc = owner_client.post(
                "/api/v1/auth/invitations/accept",
                json={"token": raw_invite_token, "password": STRONG_PW_1},
            )
            assert acc.status_code == 200
            emp_tok = acc.json()["access_token"]
            assert acc.json()["user"]["email"] == "employee@company.com"

            # Replaying single-use invitation fails
            replay = owner_client.post(
                "/api/v1/auth/invitations/accept",
                json={"token": raw_invite_token, "password": STRONG_PW_2},
            )
            assert replay.status_code == 422

            # Employee can see assigned workspace, cannot invite or access outsider workspace
            ws_emp = owner_client.get("/api/v1/workspaces", headers=_auth_header(emp_tok)).json()
            assert [w["id"] for w in ws_emp["items"]] == [ws["id"]]
            assert (
                owner_client.post(
                    "/api/v1/auth/invitations",
                    headers=_auth_header(emp_tok),
                    json={
                        "workspace_id": ws["id"],
                        "email": "hack@company.com",
                        "full_name": "Hacker",
                    },
                ).status_code
                == 403
            )

            # Register outsider in separate workspace -> strict cross-tenant isolation
            out_reg = owner_client.post(
                "/api/v1/auth/register",
                json={
                    "full_name": "Outsider User",
                    "email": "outsider@other.com",
                    "password": STRONG_PW_1,
                },
            )
            out_tok = out_reg.json()["session"]["access_token"]
            assert (
                owner_client.get(
                    f"/api/v1/workspaces/{ws['id']}", headers=_auth_header(out_tok)
                ).status_code
                == 403
            )
            assert (
                owner_client.get(
                    f"/api/v1/workspaces/{ws['id']}/tasks", headers=_auth_header(out_tok)
                ).status_code
                == 403
            )

            # Owner creates task assigned to employee; employee cannot approve own submission
            task = owner_client.post(
                f"/api/v1/workspaces/{ws['id']}/tasks",
                headers=_auth_header(owner_tok),
                json={
                    "title": "Auth Isolation Task",
                    "task_type": "GENERAL",
                    "priority": "HIGH",
                    "assignee_id": acc.json()["user"]["id"],
                },
            ).json()
            st_res = owner_client.patch(
                f"/api/v1/tasks/{task['id']}/status",
                headers=_auth_header(emp_tok),
                json={"status": "IN_PROGRESS", "expected_version": task["version_number"]},
            )
            assert st_res.status_code == 200
            sub_res = owner_client.post(
                f"/api/v1/tasks/{task['id']}/submit",
                headers=_auth_header(emp_tok),
                json={
                    "submission_note": "Done",
                    "expected_version": st_res.json()["version_number"],
                },
            )
            assert sub_res.status_code == 200
            # Self-review blocked
            assert (
                owner_client.post(
                    f"/api/v1/tasks/{task['id']}/approve",
                    headers=_auth_header(emp_tok),
                    json={"expected_version": sub_res.json()["version_number"]},
                ).status_code
                == 403
            )
            # Owner receives submission notification; employee cannot read or mark owner's alert
            owner_notifs = owner_client.get(
                "/api/v1/notifications", headers=_auth_header(owner_tok)
            ).json()
            assert owner_notifs["meta"]["total"] >= 1
            nid = owner_notifs["items"][0]["id"]
            assert (
                owner_client.post(
                    f"/api/v1/notifications/{nid}/read", headers=_auth_header(emp_tok)
                ).status_code
                == 403
            )
    finally:
        app.state.engine.dispose()


def test_password_reset_expiry_single_use_and_session_invalidation(
    test_settings: Settings,
) -> None:
    app, settings = _make_auth_app(test_settings)
    try:
        with TestClient(app) as c:
            reg = c.post(
                "/api/v1/auth/register",
                json={
                    "full_name": "Dana Reset",
                    "email": "dana@example.com",
                    "password": STRONG_PW_1,
                },
            )
            access_tok = reg.json()["session"]["access_token"]

            # Anti-enumeration: identical honest message when email provider is none
            r_real = c.post(
                "/api/v1/auth/password-reset/request", json={"email": "dana@example.com"}
            )
            r_fake = c.post(
                "/api/v1/auth/password-reset/request", json={"email": "none@example.com"}
            )
            assert r_real.status_code == 200
            assert r_fake.status_code == 200
            assert r_real.json()["email_delivery"]["sent"] is False
            assert r_real.json()["message"] == r_fake.json()["message"]

            # Seed expired token => rejected
            with app.state.session_factory() as db:
                user = UserRepository.get_by_email(db, "dana@example.com")
                assert user is not None
                raw_expired = "expired-reset-token-1234567890"
                db.add(
                    AuthOneTimeToken(
                        user_id=user.id,
                        token_purpose=AuthTokenPurpose.PASSWORD_RESET,
                        token_hash=hash_token(raw_expired),
                        expires_at=datetime.now(UTC) - timedelta(minutes=5),
                    )
                )
                raw_valid = "valid-reset-token-123456789012"
                db.add(
                    AuthOneTimeToken(
                        user_id=user.id,
                        token_purpose=AuthTokenPurpose.PASSWORD_RESET,
                        token_hash=hash_token(raw_valid),
                        expires_at=datetime.now(UTC) + timedelta(minutes=20),
                    )
                )
                db.commit()

            assert (
                c.post(
                    "/api/v1/auth/password-reset/confirm",
                    json={"token": raw_expired, "new_password": STRONG_PW_2},
                ).status_code
                == 422
            )

            # Valid single-use reset invalidates existing session immediately
            ok = c.post(
                "/api/v1/auth/password-reset/confirm",
                json={"token": raw_valid, "new_password": STRONG_PW_2},
            )
            assert ok.status_code == 200
            assert ok.json()["revoked_sessions"] >= 1
            assert c.get("/api/v1/auth/me", headers=_auth_header(access_tok)).status_code == 401

            # Replay rejected
            assert (
                c.post(
                    "/api/v1/auth/password-reset/confirm",
                    json={"token": raw_valid, "new_password": STRONG_PW_1},
                ).status_code
                == 422
            )

            # Old password fails, new password succeeds
            assert (
                c.post(
                    "/api/v1/auth/login",
                    json={"email": "dana@example.com", "password": STRONG_PW_1},
                ).status_code
                == 401
            )
            new_login = c.post(
                "/api/v1/auth/login",
                json={"email": "dana@example.com", "password": STRONG_PW_2},
            )
            assert new_login.status_code == 200
    finally:
        app.state.engine.dispose()


def test_account_activation_flow_and_jwt_redaction(test_settings: Settings) -> None:
    app, settings = _make_auth_app(test_settings, AUTH_REQUIRE_EMAIL_VERIFICATION=True)
    try:
        with TestClient(app) as c:
            reg = c.post(
                "/api/v1/auth/register",
                json={
                    "full_name": "Eve Pending",
                    "email": "eve@example.com",
                    "password": STRONG_PW_1,
                },
            )
            assert reg.status_code == 201
            assert reg.json()["account_activated"] is False
            assert reg.json()["session"] is None

            # Cannot log in before activation
            assert (
                c.post(
                    "/api/v1/auth/login",
                    json={"email": "eve@example.com", "password": STRONG_PW_1},
                ).status_code
                == 403
            )

            with app.state.session_factory() as db:
                user = UserRepository.get_by_email(db, "eve@example.com")
                assert user is not None
                raw_act = "activation-token-1234567890123"
                db.add(
                    AuthOneTimeToken(
                        user_id=user.id,
                        token_purpose=AuthTokenPurpose.ACTIVATION,
                        token_hash=hash_token(raw_act),
                        expires_at=datetime.now(UTC) + timedelta(hours=1),
                    )
                )
                db.commit()

            act_res = c.post("/api/v1/auth/activate", json={"token": raw_act})
            assert act_res.status_code == 200
            # Single-use replay rejected
            assert c.post("/api/v1/auth/activate", json={"token": raw_act}).status_code == 422

            login_res = c.post(
                "/api/v1/auth/login",
                json={"email": "eve@example.com", "password": STRONG_PW_1},
            )
            assert login_res.status_code == 200
            jwt_token = login_res.json()["access_token"]
            assert "[REDACTED_JWT]" in scrub_sensitive_text(f"leak {jwt_token}")
            assert jwt_token not in scrub_sensitive_text(f"leak {jwt_token}")

            # Password strength rejects email username
            with pytest.raises(DomainValidationError):
                validate_password_strength("Alice#12345!", email="alice@company.com")

            # Diagnostics never expose signing key
            diag_text = c.get("/api/v1/health/diagnostics").text
            assert settings.AUTH_JWT_SECRET_KEY not in diag_text
            assert json.loads(diag_text)["components"]["auth"]["status"] == "healthy"
    finally:
        app.state.engine.dispose()
