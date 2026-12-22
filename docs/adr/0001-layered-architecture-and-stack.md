# ADR-0001: Layered Monorepo Architecture and Core Stack

- **Status**: Accepted
- **Phase**: Phase 1 (Project Foundation and Architecture)
- **Date**: 2026-12-20

## Context
We are building a Csvision – Multi-Project CSV & Workflow Platform intended to evolve across 12 well-defined phases without accumulating coupling, domain-specific hacks, or security debt.

## Decision
1. **Repository Layout**: Use a single repository with clear separation between `backend/` (Python 3.11 + FastAPI), `frontend/` (React 18 + Vite + JavaScript), `docs/`, and container orchestration at the root (`docker-compose.yml`).
2. **Backend Architecture**: Adopt a strict layered layout (`api -> schemas -> services -> models/db -> storage`) using SQLAlchemy 2.x with typed `Mapped` conventions, Pydantic v2 settings/validation, and Alembic for all schema migrations.
3. **Frontend Architecture**: Use React 18 with Vite, React Router, Axios, Bootstrap 5 + CSS design tokens, and Chart.js / react-chartjs-2 ready in the foundational toolchain, keeping API client logic isolated under `src/api/`.

## Consequences
- **Positive**: Clean separation of HTTP transport, business logic, persistence, and storage makes future phases (auth, RBAC, DuckDB analytics, dashboard builder) incremental and testable.
- **Negative**: Slightly more boilerplate in Phase 1 compared to a single-file prototype, justified by long-term maintainability across 12 phases.
