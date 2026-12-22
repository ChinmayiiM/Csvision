# ADR-0004: Error Handling, Observability, and Migration Governance

- **Status**: Accepted
- **Phase**: Phase 1 (Project Foundation and Architecture)
- **Date**: 2026-12-20

## Context
Production analytical services require traceable request diagnostics, uniform API error responses, safe production defaults, and auditable database schema history.

## Decision
1. **Standardized Error Envelope**: All handled `AppError`, `HTTPException`, and `RequestValidationError` responses return `{ "error": { "code", "message", "details", "request_id" } }`. Unhandled exceptions return a generic `500` envelope without internal stack traces in non-debug mode.
2. **Structured Logging & Correlation**: Every request receives a sanitized `X-Request-ID` stored in a Python `contextvar` and emitted in structured JSON logs (or readable console logs in local development).
3. **Database Migrations**: Every schema change must go through Alembic (`backend/alembic/`). Phase 1 ships a verified baseline migration (`0001_initial_foundation`) proving `upgrade head` and `downgrade base` end-to-end.

## Consequences
- Frontend and API consumers can handle errors uniformly and correlate failed requests with backend logs via `request_id`.
- Schema drift between ORM models and PostgreSQL is prevented from Phase 1 onward.
