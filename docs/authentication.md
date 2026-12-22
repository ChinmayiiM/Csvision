# Authentication, Employee Identity & Session Management

Reference guide for **Phase 11** authentication, employee onboarding, session security, password recovery, and deployment configuration in **Csvision – Multi-Project CSV & Workflow Platform**.

---

## 1. Architecture Overview

- **Identity Model**: Reuses the existing `users` table (`0012_auth_and_sessions`) with additive columns: `password_hash` (Argon2id), `password_changed_at`, `email_verified_at`, `last_login_at`, `disabled_at`, `failed_login_attempts`, and `locked_until`. No duplicate employee tables exist.
- **Short-Lived Access Tokens**: HS256 JWTs (`AUTH_ACCESS_TOKEN_MINUTES`, default `15`) signed with `AUTH_JWT_SECRET_KEY`, carrying `sub`, `sid`, `jti`, `email`, `type="access"`, `iss`, `aud`, `iat`, `nbf`, and `exp`. Held **in memory only** on the frontend (`authTokenStore.js`; never in `localStorage`/`sessionStorage`).
- **Server-Tracked Refresh Sessions (`auth_sessions`)**: 256-bit random opaque tokens (`secrets.token_urlsafe(48)`) persisted strictly as SHA-256 digests (`refresh_token_hash`), delivered to browsers via `HttpOnly` cookie (`analytics_refresh_token`, `Path=/api/v1/auth`, `SameSite=Lax`, `Secure` required in production).
- **Rotation & Reuse Detection**: Every `POST /api/v1/auth/refresh` atomically rotates the refresh token within the same `family_id`. Presenting a previously rotated token revokes the entire session family (`revoked_reason="reuse_detected"`) and returns `401 REFRESH_TOKEN_REUSED`.
- **Immediate Revocation**: Protected requests validate **both** the JWT signature/claims and that the bound server session (`sid`) is active, unexpired, unrevoked, and belongs to an `active` non-disabled user.
- **Single-Use One-Time Tokens (`auth_one_time_tokens`)**: SHA-256-hashed expiring tokens for `activation`, `invitation`, and `password_reset`, consumed atomically via conditional `UPDATE ... WHERE consumed_at IS NULL`.
- **Authorization Integration**: All domain routes continue deriving `ActorIdentity` exclusively from `get_current_actor`, preserving Workspace (`OWNER`/`MEMBER`) and Project (`ADMIN`/`EDITOR`/`VIEWER`) RBAC, self-review guards, task/notification ownership, export guards, and isolated public share-token routes (`/shared/dashboards/:token`).
- **Removal of Development Bypass**: `DEV_IDENTITY_ENABLED=true` is strictly rejected in `development`, `staging`, and `production`. Only isolated `APP_ENV=test` pytest fixtures may opt in when no `Authorization` header is supplied.

---

## 2. Environment Configuration

```env
# Generate a strong secret (>= 32 chars):
# python -c "import secrets; print(secrets.token_urlsafe(48))"
AUTH_JWT_SECRET_KEY=<at-least-32-random-characters>
AUTH_ACCESS_TOKEN_MINUTES=15
AUTH_REFRESH_TOKEN_DAYS=7
AUTH_COOKIE_SECURE=false            # MUST be true in production
AUTH_COOKIE_SAMESITE=lax            # lax | strict
AUTH_PASSWORD_MIN_LENGTH=10
AUTH_MAX_FAILED_LOGINS=5
AUTH_LOCKOUT_MINUTES=15
AUTH_SELF_REGISTRATION_ENABLED=true
AUTH_REQUIRE_EMAIL_VERIFICATION=false
AUTH_INVITATION_TOKEN_HOURS=72
AUTH_ACTIVATION_TOKEN_HOURS=48
AUTH_PASSWORD_RESET_MINUTES=30
AUTH_APP_BASE_URL=http://localhost:5173

# Email Delivery Abstraction (none | smtp)
AUTH_EMAIL_PROVIDER=none
SMTP_HOST=
SMTP_PORT=587
SMTP_USERNAME=
SMTP_PASSWORD=
SMTP_FROM_EMAIL=
SMTP_USE_TLS=true

# Forbidden outside APP_ENV=test
DEV_IDENTITY_ENABLED=false
```

---

## 3. Initial Owner Bootstrap & CLI Administration

Pre-existing legacy accounts (such as a pre-Phase-11 workspace owner) have `password_hash = NULL` until credentials are set securely via CLI:

```bash
cd backend
# Set password on an existing owner or create a new active owner account (prompts securely):
python -m app.cli.auth bootstrap-owner --email owner@example.com --full-name "Workspace Owner"

# Generate an employee invitation for a workspace (prints one-time #token URL when SMTP is off):
python -m app.cli.auth create-invite --workspace-id <uuid> --email emp@example.com --full-name "Jane Analyst" --role MEMBER

# Disable (suspend) or re-enable a user globally (revokes all active sessions when suspended):
python -m app.cli.auth set-status --email emp@example.com --status suspended
python -m app.cli.auth set-status --email emp@example.com --status active
```

---

## 4. Email Delivery & Password Reset Configuration

- When `AUTH_EMAIL_PROVIDER=none` (default), `NullEmailProvider` logs only non-sensitive metadata (`email_purpose`, `delivered=false`) and API responses honestly report `email_delivery.sent = false`. Reset and invitation tokens are **never** exposed over HTTP responses or written to logs.
- To enable real email delivery, set `AUTH_EMAIL_PROVIDER=smtp` alongside `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, and `SMTP_USE_TLS=true`.
- Frontend links place one-time tokens in the URL **fragment** (`#token=...`) so browsers do not transmit them to HTTP access logs, and pages immediately clear them with `window.history.replaceState`.

---

## 5. Production Deployment Checklist

1. Set `APP_ENV=production`, `DEBUG=false`, `DEV_IDENTITY_ENABLED=false`.
2. Provide a unique 48-byte random `AUTH_JWT_SECRET_KEY`.
3. Enforce HTTPS and set `AUTH_COOKIE_SECURE=true`.
4. Configure explicit `ALLOWED_ORIGINS` (no `*` wildcard).
5. Run `alembic upgrade head` against PostgreSQL (`0012_auth_and_sessions`).
6. Configure `AUTH_EMAIL_PROVIDER=smtp` and verify `GET /api/v1/health/diagnostics` reports `components.auth.status = "healthy"` (never exposes signing key or credentials).
7. Restrict `AUTH_SELF_REGISTRATION_ENABLED=false` for invite-only enterprise deployments.
