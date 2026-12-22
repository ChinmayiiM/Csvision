# ADR-0002: Multi-Tenant Workspace Hierarchy and Per-Project RBAC Model

- **Status**: Accepted (Implementation scheduled for Phases 2 & 3)
- **Phase**: Phase 1 (Project Foundation and Architecture)
- **Date**: 2026-12-20

## Context
Companies need strict isolation between workspaces while allowing workspace users to collaborate across multiple projects with different permissions per project (e.g., `ADMIN` on Project A, `VIEWER` on Project B).

## Decision
1. **Two-Tier Scoping**:
   - **Workspace Tier (Phase 2)**: Users authenticate to an account linked to workspace membership (`workspaces`, `users`, `refresh_tokens`). All top-level queries require `workspace_id` derived from authenticated context — never trusted solely from client-supplied IDs without verification.
   - **Project Tier (Phase 3)**: Projects belong to one workspace. Access is governed by an explicit `project_members` association storing `(project_id, user_id, role)` where `role in {'ADMIN', 'EDITOR', 'VIEWER'}`.
2. **Database Primitives Prepared in Phase 1**:
   - SQLAlchemy `DeclarativeBase` configures deterministic constraint naming conventions (`pk`, `fk`, `uq`, `ix`, `ck`) and provides `UUIDPrimaryKeyMixin` and `TimestampMixin` so all tenant/project entities use non-enumerable UUID primary keys and UTC audit timestamps.

## Consequences
- Prevents IDOR/horizontal privilege escalation via non-sequential UUIDs combined with mandatory backend workspace + project role checks.
- Keeps Phase 1 free of premature auth/user tables while guaranteeing schema consistency when Phases 2 and 3 add migrations.
