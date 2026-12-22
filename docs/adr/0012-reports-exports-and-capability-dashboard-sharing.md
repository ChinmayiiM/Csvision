# ADR-0012: Bounded Reporting Renderers, Revision-Pinned Exports & Capability-Based Dashboard Sharing

- **Status**: Accepted
- **Phase**: Phase 9 (Reports, Exports & Controlled Dashboard Sharing)
- **Date**: 2026-12-20

## Context
Phases 1–8 established project-scoped RBAC, immutable raw/Parquet/cleaned dataset artifacts, deterministic Phase 5 analytics, published `DashboardRevision` snapshots, and explicit dataset version lifecycle controls. Phase 9 adds CSV, XLSX, and paginated PDF exports alongside revocable read-only dashboard share links without breaking tenant isolation, leaking mutable draft edits, duplicating statistical logic, or introducing premature user account authentication.

## Decision
1. **Single Analytical Source of Truth (Zero Calculation Duplication)**:
   - Dataset/analytical report exports delegate directly to existing Phase 4 (`DatasetProfile` quality reports), Phase 5 (`aggregation_service`, `trend_service`, `correlation_service`, `distribution_service`, `anomaly_service`, `relationship_service`), and Phase 8 (`compare_dataset_versions`) calculations rather than introducing a parallel reporting SQL engine.
   - Dashboard exports and public share reads invoke Phase 6 `dashboard_data_service.execute_widget_data` over an upfront-captured revision snapshot (`DashboardRevision` for `published`, locked widget snapshot for `draft`) so concurrent edits never yield mixed-version reports.
2. **Server-Side Renderers with Bounded Memory & Spreadsheet Safety**:
   - **CSV (`export_csv_renderer.py`)**: Streams DuckDB cursors in 1,000-row chunks via `fetchmany()` directly to UTF-8 temp files while enforcing row/byte caps and neutralizing spreadsheet formula triggers (`=`, `+`, `-`, `@`, `\t`, `\r`) on string cells without altering finite negative numeric scalars or leading-zero identifiers (`"00123"`).
   - **XLSX (`export_xlsx_renderer.py`)**: Uses `openpyxl` (`write_only=True` streaming for large tabular extracts, styled multi-sheet workbooks for analytical reports and dashboards) with frozen header panes, bold header rows, column filters, explicit number/date formats, `"@"` text format on string/ID cells, and <= 31-char deduplicated sheet names.
   - **PDF (`export_chart_renderer.py`, `export_pdf_renderer.py`)**: Renders headless, thread-safe Matplotlib (`Figure` + `FigureCanvasAgg`) chart PNGs without pyplot global state and compiles paginated ReportLab documents (`letter`/`A4`, `portrait`/`landscape`, running `"Page X of Y"` footers) bounded strictly by `EXPORT_MAX_PDF_PAGES` and `EXPORT_MAX_PDF_ROWS`.
3. **Export Job Lifecycle, Storage Security & Local Async Execution (`0008_reports_exports_and_sharing`)**:
   - Dedicated `export_jobs` table (`ExportJob`) tracks synchronous (`<= EXPORT_MAX_SYNC_ROWS`) and FastAPI `BackgroundTasks` local async exports (`> EXPORT_MAX_SYNC_ROWS` or `prefer_async=True`), recording tenant lineage, `config_hash`, per-actor idempotency keys, SHA-256 verification before `COMPLETED` transition, cancellation, and TTL artifact cleanup via `StorageBackend`. Process-local background execution is explicitly documented as non-distributed.
4. **Snapshot Title Preservation & Capability-Based Dashboard Sharing**:
   - Extend `dashboard_revisions` (`0008`) with `uq_dashboard_revisions_tenant_ids`, `dashboard_name`, and `dashboard_description` (backfilled from existing `dashboards`) so published exports and shared dashboards never expose post-publish draft title/widget renames.
   - `dashboard_shares` (`DashboardShare`) stores strictly a unique SHA-256 `token_hash` of a 256-bit `secrets.token_urlsafe(32)` bearer token returned once at creation, verified in constant time (`hmac.compare_digest`), bound strictly to a non-null `published_revision_id`, enforcing revocation, expiration, atomic `max_accesses` updates, `PUBLISHED` status, and Phase 8 archived-source refusal (`SHARE_REVISION_UNAVAILABLE`), alongside process-local sliding-window rate limiting and append-only `report_audit_events`.

## Consequences
- **Positive**: Exports stay numerically identical to interactive analytics and dashboards; draft mutations stay isolated from `VIEWER` exports and public shares; revocations/expiries/limits/unpublishing take effect immediately without exposing storage keys, raw tokens, or tenant IDs.
- **Negative**: `BackgroundTasks` export jobs and `PublicShareRateLimiter` are process-local rather than distributed across multi-worker deployments; PostgreSQL DDL/runtime verification remains pending a live PostgreSQL instance.
