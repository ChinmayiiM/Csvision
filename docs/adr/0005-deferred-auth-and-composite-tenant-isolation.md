# ADR-0005: Deferred Authentication Boundary and Composite-FK Tenant Isolation

- **Status**: Accepted
- **Phase**: Phase 2 (Workspace, Project & Membership Management Backend)
- **Date**: 2026-12-20

## Context
Phase 2 establishes multi-tenant workspaces, non-authentication user identity records, projects, project memberships, and centralized RBAC policies while intentionally deferring login, registration, password hashing, and JWT issuance until the final backend stage. We need strong database-level tenant integrity and a safe temporary development identity mechanism that cannot leak into production or permit arbitrary client impersonation.

## Decision
1. **Identity Abstraction (`ActorIdentity`)**:
   - Services and `permission_service` depend only on `ActorIdentity(user_id, email, full_name, status, auth_mode)` injected via `get_current_actor`.
   - In Phase 2, `resolve_development_actor` supplies a single fixed server-configured identity only when `APP_ENV in ("development", "test")` and `DEV_IDENTITY_ENABLED=true`. It ignores all HTTP headers (`X-User-ID`, etc.) and payload owner fields.
   - `Settings` rejects `DEV_IDENTITY_ENABLED=true` in `production` and `staging`. Unauthenticated requests when disabled receive `401 AUTHENTICATION_REQUIRED`.
2. **Composite Foreign Keys for Tenant & Project Isolation**:
   - `projects` exposes `UNIQUE (workspace_id, id)`.
   - `project_memberships` stores `workspace_id` and enforces composite foreign keys `(workspace_id, project_id) -> projects(workspace_id, id)` and `(workspace_id, user_id) -> workspace_memberships(workspace_id, user_id)` with `ON DELETE RESTRICT`.
3. **Soft Archival & Final Owner/Admin Protection**:
   - `DELETE /api/v1/projects/{id}` soft-archives projects (`status="archived"`) to preserve future dataset/dashboard history.
   - Workspace owner and project administrator updates/removals count active owners/admins transactionally (`FOR UPDATE` on PostgreSQL) and reject removing/demoting/suspending the final active owner or admin (`409 Conflict`).

## Consequences
- **Positive**: Swapping in JWT authentication later requires changing only `get_current_actor` and adding auth endpoints; cross-workspace project membership bugs are impossible even at the SQL layer; concurrency races on last-owner/last-admin removal are prevented.
- **Negative**: Removing a workspace member requires cleaning up their non-sole-admin project memberships inside the same transaction due to `ON DELETE RESTRICT`.
