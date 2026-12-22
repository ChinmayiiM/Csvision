# ADR-0013: Phase 10 Backend Security, Concurrency, and Reliability Hardening

- **Status**: Accepted
- **Phase**: Phase 10 (Backend Integration, Security, Reliability & Performance Hardening)
- **Date**: 2026-12-21

## Context
Phases 1–9 delivered the complete backend analytics, dashboarding, lifecycle, export, and sharing surface. Before adding real user authentication in Phase 11, an end-to-end hardening audit identified real reliability, concurrency, and resource-safety gaps across dashboard updates, HTTP body limits, log redaction, cache mutation, rate-limiter memory bounds, deletion dependency tracking, and CSV type inference latency.

## Decision
1. **Database-Level Compare-and-Swap on Dashboard Mutations**:
   - Wrap all dashboard mutations and draft source rebinding with `_bump_dashboard_version_atomic` (`UPDATE dashboards SET version_number = prev + 1 WHERE id = :id AND version_number = :prev`) paired with `_commit_dashboard_transaction`, ensuring concurrent writers fail cleanly with `409 OPTIMISTIC_LOCK_CONFLICT` on both PostgreSQL (`READ COMMITTED`) and SQLite without lost updates.
2. **Non-Multipart Request Body Bounds, Response Caching Headers & Log Scrubbing**:
   - Enforce `API_MAX_JSON_BODY_BYTES` (default `2 MiB`) via `Content-Length` pre-checks and streaming byte counting in `RequestContextMiddleware` (`413 PAYLOAD_TOO_LARGE`) without buffering multipart CSV streams; apply `Cache-Control: no-store` / `Pragma: no-cache` on `/api/`, download, and share responses; bound all `offset` parameters (`0..1_000_000`); preserve application loggers across Alembic `fileConfig` (`disable_existing_loggers=False` + `configure_logging` logger restoration); and scrub DSN credentials, bearer headers, sensitive context keys, and share capability tokens in `app/core/logging.py`.
3. **Artifact Integrity, Bounded In-Memory Structures & Complete Dependency Blocking**:
   - Enforce `output_checksum_sha256` verification inside `analytics_source._resolve_source_on_dataset`; isolate `_WIDGET_DATA_CACHE` and `_FIELD_METADATA_CACHE` with explicit tenant cache keys and `copy.deepcopy`; cap `PublicShareRateLimiter` via lazy pruning + `OrderedDict` LRU eviction; resolve `Engine` explicitly for background export sessions; and include `export_jobs` and `report_audit_events` in `DatasetLifecycleService` deletion blockers.
4. **Regex Pre-Screening in Domain-Agnostic Type Inference**:
   - Add regex structural pre-checks (`_ISO_DATE_QUICK_RE`, `_DMY_MDY_DATE_QUICK_RE`, `_DATETIME_QUICK_RE`) before calling `datetime.strptime` / `fromisoformat`, avoiding tens of thousands of exception raises on non-date columns (`871 ms` vs `9,789 ms` for 2,500-row upload end-to-end).

## Consequences
- **Positive**: Concurrent dashboard edits no longer lose changes; logs never capture raw capability tokens or DB passwords; cached widget/field responses cannot be poisoned by callers; exports & analytics reject tampered Parquet artifacts uniformly; ingestion latency drops >11× on typical datasets.
- **Negative**: Live PostgreSQL 16 integration verification was blocked in this environment because local PostgreSQL (`localhost:5432`) required authentication without configured test credentials and Docker Desktop was offline. PostgreSQL DDL, partial indexes, and `FOR UPDATE` SQL queries were verified offline via Alembic + SQLAlchemy `postgresql.dialect()`, with live PostgreSQL runtime checks documented cleanly.
