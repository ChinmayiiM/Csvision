# ADR-0009: Automatic Dashboard Generation, Responsive 12-Column Layouts, and Immutable Published Revisions

- **Status**: Accepted
- **Phase**: Phase 6 (Automatic Dashboard Generation & Dashboard Management APIs)
- **Date**: 2026-12-20

## Context
Phase 5 introduced domain-agnostic analytical primitives (`numeric`, `categorical`, `aggregate`, `trend`, `correlation`, `distribution`, `outliers`, `relationships`, `auto_discovery`). Phase 6 builds reusable, multi-dataset dashboards that transform these capabilities into persisted layouts and widgets while isolating unreviewed draft edits from published Viewer snapshots, defending against runtime filter injection, and tracking exact dataset version/cleaning-run lineage.

## Decision
1. **Working Draft vs Immutable Published Snapshot Isolation (`dashboards` + `dashboard_widgets` + `dashboard_revisions`)**:
   - Live author mutations operate against `dashboards` and `dashboard_widgets`, protected by `version_number` optimistic concurrency (`409 OPTIMISTIC_LOCK_CONFLICT` when `expected_version` mismatches) and creating incremental `dashboard_revisions` snapshots on creation/generation/edits.
   - `POST /dashboards/{dashboard_id}/publish` (`ADMIN` only via `PUBLISH_DASHBOARD`) validates all visible widgets and layouts, captures an immutable `is_published_snapshot=True` revision, and sets `published_revision_id`.
   - `VIEWER` users and explicit `?snapshot=published` queries always read from `published_revision_id` (`widgets_snapshot`, `layout_config`, `default_filters`), ensuring post-publication draft edits or widget deletions never leak prematurely.
   - Active (non-archived) dashboards enforce case-insensitive, trimmed unique names per project via partial unique index `ix_dashboards_project_active_name_unique` (`WHERE status != 'ARCHIVED'`); archiving releases the name for reuse.
2. **Composite Tenant & Source Integrity**:
   - `dashboard_widgets` enforces four `ON DELETE RESTRICT` composite foreign keys linking `(workspace_id, project_id)` to `dashboards` and `(dataset_id, dataset_version_id, cleaning_run_id)` to `datasets`, `dataset_versions`, and `dataset_cleaning_runs`.
   - Widgets store `expected_source_checksum`; runtime reads verify current `StorageBackend` SHA-256 checksums (`409 SOURCE_CHECKSUM_MISMATCH` on unexpected drift). Archived datasets remain readable as historical snapshots (`dataset_archived=True`), while binding new widgets to archived datasets is blocked (`409 ARCHIVED_DATASET_SOURCE`).
3. **12-Column Library-Agnostic Grid & Schema-Grounded Validation**:
   - `dashboard_layout_service.py` validates pixel-free desktop 12-column coordinates (`position_x`, `position_y`, `width`, `height`), widget-type dimension bounds, non-overlap (`allow_overlap=False` default), and computes breakpoint hints (`lg`/`md`/`sm`).
   - All 11 widget/chart configurations (`kpi`, `table`, `bar`, `line`, `area`, `pie`, `donut`, `histogram`, `scatter`, `heatmap`, `quality`, `text`) validate strictly against Pydantic schemas and actual dataset column types, rejecting non-numeric `SUM`/`AVG` and identifier arithmetic.
4. **Shared Filters, Runtime Filter Allowlists & Bounded Caching**:
   - Dashboard-level `default_filters` declare explicit `{ dataset_id, column }` mappings so multi-dataset dashboards never silently filter unrelated sources.
   - Runtime `filters` (`FilterGroup`) are permitted only on explicit `allowed_filter_columns` or mapped dashboard filter columns and compile solely through Phase 5 `filter_service.py`.
   - Process-local bounded `OrderedDict` LRU caching (`128` entries) hashes dashboard/widget IDs, source version/cleaning run, checksum, dataset status, widget config, effective filters, and table pagination to prevent stale reads without introducing external cache dependencies.

## Consequences
- **Positive**: Safe draft experimentation without altering published dashboards; zero raw SQL or client JS library lock-in; complete cross-tenant/cross-project isolation; and crisp REST contracts ready for future Phase 7 customization and frontend UI integration.
- **Negative**: Synchronous DuckDB execution applies per widget `GET .../data` request, and process-local LRU caching is not shared across multiple Gunicorn/Uvicorn workers.
