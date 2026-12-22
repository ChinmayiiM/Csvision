# Csvision – Multi-Project CSV & Workflow Platform — Architecture Specification

## 1. Executive Summary

Csvision – Multi-Project CSV & Workflow Platform is a multi-tenant, domain-agnostic analytics web application enabling organizations ("Workspaces") to create isolated analytics projects, ingest arbitrary structured CSV datasets, assess data quality, compute general-purpose statistical and analytical summaries, and collaborate through project-level Role-Based Access Control (RBAC).

No analytics logic is hardcoded to any specific industry (e.g., sales, finance, HR, inventory). All profiling, inference, querying, and visualization operate dynamically from inferred column semantic types (`numeric`, `categorical`, `datetime`, `boolean`, `identifier`, `text`) and metadata descriptors.

---

## 2. Multi-Tenant Product Hierarchy

```text
Platform
  └── Company / Workspace (workspaces)
        ├── Users (users — identity records; auth credentials deferred)
        ├── Workspace Memberships (workspace_memberships: OWNER | MEMBER)
        └── Projects (projects — workspace-scoped, active | archived)
              ├── Project Members (project_memberships: ADMIN | EDITOR | VIEWER)
              ├── Datasets (Phase 3+)
              │     ├── Dataset Versions (immutable raw upload + normalized Parquet snapshots)
              │     ├── Dataset Profiles & Data Quality Reports (Phase 4+)
              │     ├── Dataset Cleaning Runs (non-destructive derived Parquet artifacts)
              │     └── Dataset Analyses (Phase 5+: source-tracked deterministic summaries)
              ├── Dashboards (Phase 6+: DRAFT/PUBLISHED/ARCHIVED dashboards, 12-col layout & revisions)
              │     └── Dashboard Widgets & Charts (Phase 6+: KPI/table/8 chart types/quality/text)
              └── Exports
```

### Tenant & Project Isolation Rules
1. **Workspace Boundary (Hard Tenant Isolation)**: Every project belongs to exactly one `Workspace`. Queries and repositories scope by `workspace_id`, and `scoping_service` validates workspace membership before accessing any workspace or project resource.
2. **Database Composite Foreign Key Enforcement**:
   - `projects` enforces `UNIQUE (workspace_id, id)` and `UNIQUE (workspace_id, slug)`.
   - `project_memberships` stores `workspace_id` alongside `project_id` and `user_id`, enforcing:
     - `FOREIGN KEY (workspace_id, project_id) REFERENCES projects(workspace_id, id) ON DELETE RESTRICT`
     - `FOREIGN KEY (workspace_id, user_id) REFERENCES workspace_memberships(workspace_id, user_id) ON DELETE RESTRICT`
   - Consequently, neither application bugs nor raw SQL can assign a non-workspace-member to a project or link a membership across workspaces.
3. **Project Boundary (Per-Project RBAC)**: A user may belong to multiple projects within their workspace with **independent roles** (`ADMIN`, `EDITOR`, `VIEWER`). Workspace `MEMBER`s do not automatically receive project access.
4. **Storage Key Partitioning**: Stored artifacts follow deterministic hierarchical namespaces:
   `workspaces/{workspace_id}/projects/{project_id}/datasets/{dataset_id}/versions/{version_id}/...`

---

## 3. System Architecture (Layered Design)

```text
+-------------------------------------------------------------------+
|                   Frontend SPA (React 18 + Vite)                  |
|  React Router | Axios Client | Bootstrap + Custom CSS | Chart.js  |
+---------------------------------+---------------------------------+
                                  | HTTPS / JSON (REST API v1)
                                  v
+-------------------------------------------------------------------+
|                  Backend API Gateway (FastAPI)                    |
|  Request ID & Logging | Security Headers | CORS | Exception Layer |
+---------------------------------+---------------------------------+
                                  |
        +-------------------------+-------------------------+
        v                         v                         v
+---------------+       +-------------------+     +-----------------+
| Application   |       | Security & RBAC   |     | Storage Layer   |
| Services &    |       | Permission Engine |     | Abstraction     |
| Repositories  |       | & Scoping Service |     | LocalFS (dev)   |
| (Workspaces,  |       | (Identity decoupl-|     | Object Store    |
|  Projects,    |       |  ed via ActorId)  |     | (future S3/GCS) |
|  Memberships) |       +-------------------+     +-----------------+
+-------+-------+
        |
        v
+---------------+
| PostgreSQL 16 |
| (SQLAlchemy 2 |
|  + Alembic)   |
+---------------+
```

### Backend Layering Conventions (`backend/app/`)
- **`api/v1/`**: Thin HTTP transport handlers (`datasets.py`, `dataset_lifecycle.py`, `profiling.py`, `cleaning.py`, `analytics.py`, `dashboards.py`, `dashboard_builder.py`, `exports.py`, `dashboard_shares.py`, `workspaces.py`, `projects.py`, `health.py`, `system.py`) using `deps.py` (`get_current_actor`, `get_db`, `get_storage`). `dataset_lifecycle_router` mounts ahead of `datasets_router` so literal `/versions/compare` resolves before `{version_id}`. Public share routes bypass user `get_current_actor` cleanly and validate capability tokens directly. No permission logic or raw SQL inside route functions.
- **`schemas/`**: Pydantic v2 request/response DTOs and validation models (`common.py`, `system.py`, `workspace.py`, `project.py`, `dataset.py`, `dataset_lifecycle.py`, `profiling.py`, `cleaning.py`, `analytics.py`, `dashboard.py`, `dashboard_customization.py`, `export_report.py`, `dashboard_share.py`).
- **`services/`**:
  - `permission_service.py`: Centralized policy matrices (`WORKSPACE_ROLE_PERMISSIONS`, `PROJECT_ROLE_PERMISSIONS`), `evaluate_*` / `require_*` helpers, and `ActorIdentity` contract.
  - `scoping_service.py`: Reusable `resolve_workspace_access` and `resolve_project_access` enforcing 5-step tenant/project isolation and IDOR checks.
  - `workspace_service.py`, `project_service.py`, `user_service.py`, `health_service.py`: Transactional orchestration, final-owner/final-admin protections, and soft archival.
  - `dataset_service.py`, `csv_detector.py`, `type_inference.py`, `analytical_converter.py`: Streaming upload preview/ingestion, encoding/delimiter/header detection, non-lossy column type inference, and DuckDB/PyArrow Parquet conversion.
  - `profiling_service.py`, `quality_service.py`, `cleaning_service.py`: Bounded-memory DuckDB profiling, rule-based quality validation, non-persisted cleaning preview, and non-destructive `cleaned.parquet` generation.
  - `analytics_source.py`, `filter_service.py`, `aggregation_service.py`, `trend_service.py`, `correlation_service.py`, `distribution_service.py`, `anomaly_service.py`, `relationship_service.py`, `analytics_service.py`: Source lineage validation, parameterized filter compilation, modular DuckDB statistical/trend/correlation/distribution/outlier/relationship engines, and persistent analysis orchestration.
  - `dashboard_layout_service.py`, `widget_validation_service.py`, `dashboard_recommender.py`, `dashboard_data_service.py`, `dashboard_theme_service.py`, `dashboard_interaction_service.py`, `dashboard_validation_service.py`, `dashboard_builder_service.py`, `dashboard_service.py`: Multi-breakpoint (`lg`/`md`/`sm`) responsive layout validation/packing, strict per-widget presentation/formatting validation, controlled theme presets, acyclic DAG widget interaction validation/execution, centralized pre-save configuration validator, schema-aware builder discovery metadata, bounded LRU-cached Phase 5 widget execution, and atomic draft/published revision lifecycle management.
  - `dataset_lifecycle_service.py`, `dataset_comparison_service.py`: Single-active version promotion/rollback with artifact & SHA-256 revalidation, compare-and-swap + `FOR UPDATE` concurrency locking, bounded version diffing, full lineage & redacted dependency inspection, archival/restore mutation guards, retention evaluation, protected dataset deletion, audit event history, and explicit atomic draft dashboard source rebinding.
  - `export_safety.py`, `export_csv_renderer.py`, `export_xlsx_renderer.py`, `export_chart_renderer.py`, `export_pdf_renderer.py`, `analytical_report_service.py`, `export_service.py`, `share_rate_limiter.py`, `dashboard_share_service.py`: Formula-safe streaming CSV, multi-sheet styled XLSX (`openpyxl`), headless Matplotlib charts + ReportLab paginated PDFs, Phase 4/5/8 analytical report adaptation, synchronous & local-background `ExportJob` orchestration with SHA-256 + TTL retention, revocable revision-pinned `DashboardShare` management, and sliding-window rate-limited public reads.
- **`repositories/`**: Encapsulated SQLAlchemy 2.x queries (`UserRepository`, `WorkspaceRepository`, `ProjectRepository`, `DatasetRepository`, `DatasetLifecycleRepository`, `ProfilingRepository`, `AnalyticsRepository`, `DashboardRepository`, `ExportRepository`, `DashboardShareRepository`) enforcing workspace/project filters, batched joins, and `FOR UPDATE` concurrency locks.
- **`models/`**: SQLAlchemy 2.x ORM models (`Workspace`, `User`, `WorkspaceMembership`, `Project`, `ProjectMembership`, `Dataset`, `DatasetVersion`, `DatasetLifecycleEvent`, `DatasetProcessingJob`, `DatasetProfile`, `DatasetCleaningRun`, `DatasetAnalysis`, `Dashboard`, `DashboardWidget`, `DashboardRevision`, `ExportJob`, `DashboardShare`, `ReportAuditEvent`) using shared mixins (`UUIDPrimaryKeyMixin`, `TimestampMixin`), portable `Enum` constraints, and `RESTRICT` composite foreign keys.
- **`db/`**: Engine factory (with PostgreSQL pooling and SQLite `PRAGMA foreign_keys=ON` for tests), `session_scope`, `get_db`, and Alembic integration.
- **`storage/`**: Abstract `StorageBackend` supporting chunked streaming, SHA-256 verification, atomic writes, and path-traversal containment.
- **`core/`**: Environment-based `Settings` (`pydantic-settings`), restricted `identity.py` dev-identity resolver, structured JSON/console logging, security middleware, and centralized `AppError` exception hierarchy.
- **`utils/`**: Deterministic slug validation/generation (`slugs.py`), upload sanitization/magic-byte streaming validation (`file_validation.py`), and safe DuckDB identifier/literal quoting, bounded-time query execution (`execute_duckdb_fetchall`), and scratch materialization (`duckdb_helpers.py`).

### Frontend Layering Conventions (`frontend/src/`)
- **`config/`**: Vite environment resolution (`env.js`).
- **`api/`**: Centralized Axios HTTP client (`client.js`) with `AbortController` request cancellation, multipart upload handling, GET/POST binary download helpers (`downloadBinary`, `downloadBinaryPost`), normalized error envelopes, and modular endpoint clients (`systemApi.js`, `workspacesApi.js`, `projectsApi.js`, `datasetsApi.js`, `profilingApi.js`, `cleaningApi.js`, `lifecycleApi.js`, `analyticsApi.js`, `dashboardsApi.js`, `exportsApi.js`, `sharesApi.js`).
- **`context/` & `hooks/`**: `WorkspaceContext` (tenant/project scoping + `workspaceEpoch` stale-state invalidation), `ToastContext`, and `useSystemDiagnostics`.
- **`components/` & `layouts/`**: Responsive `AppShell` (sidebar with active `Workspaces`, `Projects`, `Datasets`, `Analytics`, `Dashboards`, `Reports`, mobile drawer toggle, workspace switcher), `Breadcrumbs`, `PageHeader`, `DataTable`, `SearchFilterBar`, `PaginationControls`, `ConfirmDialog`, `StatCard`, `StatusBadge`, `ErrorAlert`, `ToastContainer`, SVG `LineageGraph`, `analytics/FilterBuilder`, `analytics/AnalyticsResultView`, and `widgets/` (`WidgetRenderer` for all 12 widget types + `WidgetConfigForm`).
- **`pages/`**: Code-split views across `HomePage`, `workspaces/`, `projects/`, `datasets/` (with 9 modular tabs), `analytics/` (`AnalyticsStudioPage`), `dashboards/` (`DashboardsPage`, `DashboardDetailPage`, `DashboardBuilderPage`, `DashboardViewerPage`, `DashboardSharingPage`), `reports/` (`ReportsPage`), and `sharing/` (`PublicSharedDashboardPage` isolated outside `WorkspaceProvider`/`AppShell`).
- **`routes/`, `utils/`, `styles/`, `tests/`**: Lazy-loaded React Router v6 tree, Chart.js registration & display formatters (`chartSetup.js`), filter AST builders (`filterHelpers.js`), widget defaults (`widgetDefaults.js`), blob save utility (`download.js`), semantic CSS design tokens (`tokens.css` + `global.css` with dark/responsive dashboard grids), and Vitest + React Testing Library suites.

---

## 4. Universal CSV Ingestion & Storage Architecture (Phase 3 Active)

1. **Streaming Validation & Security**: Uploads stream in 64 KB chunks to isolated temporary storage (`CSV_TEMP_DIR`), validating `.csv` extension, binary magic signatures, NUL bytes, and `CSV_MAX_FILE_SIZE_BYTES` mid-stream while computing SHA-256 checksums.
2. **Format Detection (`csv_detector.py`)**: Detects `utf-8`, `utf-8-sig` (BOM), and printable `cp1252` strictly without silent corruption; detects `,`, `;`, `\t`, `|` delimiters using quote-aware parsing; distinguishes headers from data rows; and validates blank/duplicate headers, inconsistent column counts, and row/column limits (`CSV_MAX_ROWS`, `CSV_MAX_COLUMNS`).
3. **Domain-Agnostic Type Inference (`type_inference.py`)**: Infers `INTEGER`, `DECIMAL`, `BOOLEAN`, `DATE`, `DATETIME`, `TEXT`, or `UNKNOWN` with confidence and nullability over bounded samples (`CSV_INFERENCE_SAMPLE_ROWS`). Leading-zero values, identifier column names (`*_id`, `*_code`, `sku`, `zip*`, etc.), mixed types, and ambiguous `MM/DD` vs `DD/MM` dates stay `TEXT` without lossy conversion.
4. **Analytical Parquet Representation (`analytical_converter.py`)**: Converts validated CSVs to ZSTD-compressed Parquet using DuckDB's Relational API (`256MB` memory cap) reading CSV text with `na_values=[""]` and `allow_quoted_nulls=False` so literal `"NULL"` / `"N/A"` tokens and quoted empty strings (`""`) remain verbatim in `TEXT` columns while explicitly typed columns normalize null tokens cleanly; falls back automatically to chunked Pandas + PyArrow `ParquetWriter` for multi-format or late-row mixed types.
5. **Immutable Persistence & Tenant Scoping**: `Dataset`, `DatasetVersion`, and `DatasetProcessingJob` enforce composite tenant foreign keys (`workspace_id, project_id`) and store immutable `raw.csv` + `data.parquet` under server-generated keys via `StorageBackend`. Internal storage keys are never returned by API responses.
6. **Large-File Boundary**: Ingestion currently runs synchronously in bounded memory (`CSV_MAX_FILE_SIZE_BYTES`, default 50 MB). Very large multi-hundred-MB datasets can later reuse `DatasetProcessingJob` with an out-of-process worker without changing schemas or APIs.

---

## 5. Data Profiling, Quality Validation & Non-Destructive Cleaning (Phase 4 Active)

1. **DuckDB Bounded-Memory Profiling (`profiling_service.py`)**: Materializes `data.parquet` from `StorageBackend` into temporary scratch storage and runs batched aggregate SQL queries capped at `256 MB` (`threads=2`, temp spill directory under `CSV_TEMP_DIR`). Dynamic identifiers always flow through column-existence checks and `quote_ident`.
2. **Non-Identifier Preservation**: Structural identifier columns (`is_identifier_like=True`) skip arithmetic aggregations (`mean`, `stddev`, `sum`, quantiles) and outlier checks so IDs are never treated as quantitative metrics.
3. **Rule-Based Quality Engine (`quality_service.py`)**: Evaluates 18 domain-agnostic quality checks (`EMPTY_DATASET` through `NUMERIC_OUTLIERS`) with consistent `INFO`–`CRITICAL` severity bands and `<= 5` truncated example values.
4. **Non-Destructive Cleaning Engine (`cleaning_service.py`)**:
   - **Preview**: Runs ordered deterministic operations across temporary DuckDB tables, measuring before/after row & column counts, nulls added/removed, cell modifications, duplicate rows removed, conversion failures, and `<= 20` sample rows without touching database rows or `StorageBackend`.
   - **Apply & Lineage (`DatasetCleaningRun`)**: Writes derived `cleaned.parquet` artifacts atomically under `workspaces/{wid}/projects/{pid}/datasets/{did}/versions/{vid}/cleaned/{run_id}/cleaned.parquet`, enforcing composite foreign keys (`source_version_id` within owning tenant/dataset) and partial unique indexes preventing concurrent active duplicate runs or conflicting `idempotency_key` reuse.
   - **Limitations**: Synchronous HTTP execution and cross-store PostgreSQL/filesystem compensation (`storage.delete` + `FAILED` DB state) apply until formal versioning/async execution phases.

---

## 6. Universal Automatic Analytics & Intelligence Engine (Phase 5 Active)

1. **Explicit Source Lineage (`analytics_source.py`)**: Every analytical operation operates strictly on either `DatasetVersion` (`data.parquet`) or an explicitly selected `COMPLETED` `DatasetCleaningRun` (`cleaned.parquet`), verified against dataset/project/workspace scope and recording the source Parquet's SHA-256 checksum inside `DatasetAnalysis`.
2. **Parameterized AST Filtering & Query Guardrails**: `filter_service.py` compiles nested boolean ASTs (`depth <= 3`, `rules <= 25`, `IN <= 100`, `string len <= 500`) using allowlisted operators and positional `?` parameters without ever allowing client SQL expressions. Queries execute under `duckdb_connection` (`256 MB` cap) and `ANALYTICS_QUERY_TIMEOUT_SECONDS` wall-clock interruption (`conn.interrupt()`).
3. **Domain-Agnostic Intelligence & Modular Engines**: `aggregation_service.py`, `trend_service.py`, `correlation_service.py`, `distribution_service.py`, `anomaly_service.py`, and `relationship_service.py` evaluate numeric metrics, categorical distributions, multi-column aggregations, naive-UTC trends, Pearson/Spearman correlations, histograms, IQR/Z-score outliers, ANOVA $\eta^2$ associations, and automatic recommendations without business-domain hardcoding or AI/LLM inference.
4. **Bounded Persistence (`DatasetAnalysis`)**: Results `<= ANALYTICS_INLINE_RESULT_MAX_BYTES` persist inline in `result_payload`; larger results stream atomically to `StorageBackend` under tenant-scoped `result.json` keys without exposing internal storage paths.

---

## 7. Automatic Dashboard Generation & Management (Phase 6 Active)

1. **Tenant-Isolated Persistence & Revisions (`Dashboard`, `DashboardWidget`, `DashboardRevision`)**: Dashboards support `DRAFT`, `PUBLISHED`, and `ARCHIVED` states with project-scoped case-insensitive uniqueness over active names (`status != 'ARCHIVED'`), optimistic concurrency locking via `version_number` (`expected_version`), and four `RESTRICT` composite foreign keys per widget binding `(workspace_id, project_id)` to the owning dashboard, dataset, `DatasetVersion`, and optional `COMPLETED` `DatasetCleaningRun`.
2. **Domain-Agnostic Recommendation & Generation (`dashboard_recommender.py`)**: Synthesizes up to `DASHBOARD_MAX_RECOMMENDATIONS` widgets from Phase 4 profiles, quality summaries, and Phase 5 analytical recommendations without LLM/domain assumptions—respecting identifier safeguards, cardinality caps, and empty/low-signal datasets—persisting generated dashboards exclusively in `DRAFT`.
3. **12-Column Responsive Layout & Strict Validation (`dashboard_layout_service.py`, `widget_validation_service.py`)**: Enforces library-agnostic 12-column coordinates (`column`, `row`, `width`, `height`), explicit bounds, responsive hints, and overlap rejection (`allow_overlap=False` default) while validating KPI, table, 8 chart types (`bar`, `line`, `area`, `pie`, `donut`, `histogram`, `scatter`, `heatmap`), `quality`, and `text` widgets against their bound source schema.
4. **Immutable Publication Snapshots & Runtime Execution (`dashboard_service.py`, `dashboard_data_service.py`)**: `POST /publish` (ADMIN/workspace OWNER only; denied to EDITOR/VIEWER) captures an immutable `DashboardRevision` snapshot (`published_revision_id`) so subsequent draft edits never leak to `VIEWER` users. Widget execution routes exclusively through Phase 5 analytics with dashboard/widget/runtime filter intersection, source checksum verification, and a bounded 128-entry LRU cache.

---

## 7A. Advanced Dashboard Customization & Builder Discovery (Phase 7 Active)

1. **Schema-Versioned JSON Extension Without Unnecessary DDL (`schema_version = 2`)**: Extended `DashboardThemeConfig`, `LayoutGridConfig` (per-breakpoint `lg`/`md`/`sm`), `WidgetDisplayOptionsConfig`, `DashboardFilterSpec` (`filter_type`, `allowed_operators`, `target_widget_ids`), and per-widget configuration schemas inside existing `Dashboard` / `DashboardWidget` / `DashboardRevision` JSON columns under strict `extra="forbid"`, depth (`<= DASHBOARD_MAX_CONFIG_DEPTH`), and UTF-8 byte-size (`<= DASHBOARD_MAX_CONFIG_BYTES`) bounds while preserving backward-compatible interpretation of legacy Phase 6 payloads.
2. **Controlled Themes & Library-Agnostic Breakpoints (`dashboard_theme_service.py`, `dashboard_layout_service.py`)**: Enforces 4 built-in presets (`minimal`, `professional`, `compact`, `analytical`) with hex-only colors, allowlisted typography/spacing enums, HTML/CSS/script/template injection rejection, and proportional responsive minimum-width scaling on narrow viewports (`md` tablet default `8` cols, `sm` mobile `1–6` cols).
3. **Multi-Dataset Filters & Acyclic Interaction DAG (`dashboard_interaction_service.py`)**: Verifies mapped dataset column type consistency, operator compatibility, and widget allowlists (`target_widget_ids` + `allowed_filter_columns`). Widget interactions persist on their source widget (`display_options.interactions`) so `DashboardRevision.widgets_snapshot` isolates post-publish draft customization from `VIEWER` views, validated via 3-color DFS cycle detection and depth limits (`<= DASHBOARD_MAX_INTERACTION_DEPTH`).
4. **Schema-Aware Metadata & Caching (`dashboard_builder_service.py`)**: Batches version/cleaning-run lookups cleanly and caches dataset field capabilities strictly *after* RBAC authorization (`INSPECT_DATA`), keyed by tenant, dataset, version, cleaning run, checksum, and profile identity.

---

## 7B. Dataset Versioning & Lifecycle Management (Phase 8 Active)

1. **Single-Active Version Guarantee**: `Dataset.active_version_id` (`fk_datasets_active_version`, `use_alter=True`, `ondelete="RESTRICT"`) pairs with `DatasetVersion.lifecycle_status` (`PENDING`, `PROCESSING`, `READY`, `ACTIVE`, `SUPERSEDED`, `FAILED`, `ARCHIVED`) and partial unique index `ix_dataset_versions_single_active_unique` (`WHERE lifecycle_status = 'ACTIVE'`) so concurrent promotions or rollbacks cannot produce multiple `ACTIVE` versions. New uploads arrive as `READY` and never auto-promote.
2. **Pre-Promotion Revalidation & Concurrency Protection**: Every promote/rollback revalidates `COMPLETED` processing status, non-archived status, immutable raw + analytical artifact presence, live SHA-256 verification, and optional `DATASET_PROMOTION_REQUIRE_PROFILE` before updating `prev_active -> SUPERSEDED` and `target -> ACTIVE` inside an optimistic `lifecycle_revision` compare-and-swap + `FOR UPDATE` transaction (`409 LIFECYCLE_CONCURRENCY_CONFLICT`).
3. **Immutable Audit & Archival Guardrails**: `DatasetLifecycleEvent` records all lifecycle transitions under tenant-scoped `RESTRICT` foreign keys. Archiving a dataset preserves historical reads while blocking uploads, promotions/rollbacks, new profiles, cleaning applies, saved analytics runs (`DATASET_ARCHIVED`), and new widget bindings. Destructive deletion defaults to disabled (`DATASET_ALLOW_DESTRUCTIVE_DELETE=false`) and checks `DatasetLifecycleRepository` dependencies first, logging `DATASET_DELETION_BLOCKED` on conflict.
4. **Explicit Dashboard Snapshot Separation**: Published `DashboardRevision` snapshots stay immutable through dataset promotions, rollbacks, and archival; updating draft dashboards to a new version or cleaning run occurs explicitly via `POST /api/v1/dashboards/{dashboard_id}/rebind-sources`.

---

## 7C. Reporting, Exports & Controlled Dashboard Sharing (Phase 9 Active)

1. **Unified Analytical & Dashboard Delegation**: Analytical report exports (`overview`, `numeric`, `categorical`, `grouped_aggregation`, `trend`, `correlation`, `distribution`, `outliers`, `relationships`, `quality`, `version_comparison`) invoke the exact Phase 4/5/8 calculation engines; dashboard exports render from an upfront-pinned `DashboardRevision` (or locked draft widgets for permitted `ADMIN`/`EDITOR` actors) via Phase 6 `execute_widget_data`, ensuring numbers never diverge across UI APIs and downloads.
2. **Format Safety & Resource Guardrails**: `export_safety.py` neutralizes leading formula triggers (`=`, `+`, `-`, `@`, `\t`, `\r`) on string cells while keeping finite negative numeric scalars uncorrupted and preserving leading-zero identifiers (`"00123"`). Streaming chunked CSV, bounded `openpyxl` XLSX (`write_only=True` streaming + styled multi-sheet workbooks), and ReportLab + headless Matplotlib PDFs enforce `EXPORT_MAX_ROWS`, `EXPORT_MAX_XLSX_ROWS`, `EXPORT_MAX_PDF_ROWS`, `EXPORT_MAX_PDF_PAGES`, `EXPORT_MAX_BYTES`, and `EXPORT_EXECUTION_TIMEOUT_SECONDS`.
3. **Export Jobs, Retention & Process-Local Caveat**: `ExportJob` records execute synchronously below `EXPORT_MAX_SYNC_ROWS` or queue onto FastAPI `BackgroundTasks` locally (`background_local`), writing tenant-scoped objects via `StorageBackend`, verifying SHA-256 checksums before `COMPLETED`, expiring after `EXPORT_ARTIFACT_TTL_HOURS`, and cleaning storage files cleanly via `cleanup-expired` or expiry-on-download. Multi-worker deployments require an out-of-process queue for distributed execution.
4. **Capability-Based Dashboard Sharing**: `DashboardShare` binds exclusively to an active `PUBLISHED` `DashboardRevision` (`published_revision_id`) using a 256-bit `secrets.token_urlsafe(32)` token returned once on create and persisted strictly as a SHA-256 `token_hash`. Access checks enforce constant-time digest comparison, revocation, expiry, atomic `max_accesses` increments, unpublished/archived dashboard/dataset refusal (`SHARE_REVISION_UNAVAILABLE`), process-local rate limiting (`SHARE_PUBLIC_RATE_LIMIT_PER_MINUTE`), and append-only `ReportAuditEvent` logs without storing raw tokens or internal storage paths.

---

## 7D. Backend Hardening & PostgreSQL Verification Procedure (Phase 10 Active)

1. **Database Compare-and-Swap Concurrency**: All dashboard updates (`dashboard_service.py`) and draft source rebinds (`dataset_lifecycle_service.py`) execute `_bump_dashboard_version_atomic` (`UPDATE dashboards SET version_number = prev + 1 WHERE id = :id AND version_number = :prev`) paired with `_commit_dashboard_transaction`, turning lost-update races into deterministic `409 OPTIMISTIC_LOCK_CONFLICT` responses across both SQLite and PostgreSQL.
2. **HTTP Request Limits, Response Security Headers & Log Redaction**: `RequestContextMiddleware` enforces `API_MAX_JSON_BODY_BYTES` (via `Content-Length` pre-checks and streaming byte bounds without buffering multipart CSV streams) returning `413 PAYLOAD_TOO_LARGE`, applies `Cache-Control: no-store` and `Pragma: no-cache` on `/api/` responses, and masks capability tokens in access logs. `app/core/logging.py` redacts DSN credentials, bearer headers, sensitive context keys (`token`, `secret`, `password`, `storage_key`), and share paths across logs and tracebacks. List routes bound `offset <= 1_000_000`.
3. **Integrity, Bounded Caches & Dependency Completeness**: `_resolve_source_on_dataset` verifies `output_checksum_sha256` on cleaned Parquet sources; widget & builder LRU caches isolate tenant keys and deep-copy payloads; `PublicShareRateLimiter` bounds memory with lazy expiry + LRU eviction; and `DatasetLifecycleRepository` includes `export_jobs` and `report_audit_events` in dependency/deletion blocking checks. Regex pre-checks in `type_inference.py` eliminate redundant `strptime` exception overhead on non-date columns.
4. **Live PostgreSQL Verification Procedure**: Offline PostgreSQL upgrade (`767` lines) and downgrade (`356` lines) DDL scripts, partial unique indexes, `FOR UPDATE` queries, and `0` Alembic metadata drift were verified via Alembic offline SQL generation and SQLAlchemy `postgresql.dialect()`. Whenever running against an isolated PostgreSQL 16 test database (`TEST_DATABASE_URL`), execute:
   - `alembic -x db_url=$TEST_DATABASE_URL upgrade head`
   - `pytest -v` (with `TEST_DATABASE_URL` set to the isolated PostgreSQL test DB)
   - `alembic -x db_url=$TEST_DATABASE_URL downgrade base && alembic -x db_url=$TEST_DATABASE_URL upgrade head`

---

## 7E. Team & Task Management, In-App Notifications & Reminder Worker (Task Phases 1–9 Active)

1. **Task Domain & Tenant-Scoped Integrity (`0009`, `0010`)**: Reuses `workspaces`, `projects`, `users`, `workspace_memberships`, and `project_memberships` for `tasks`, `task_comments`, and append-only `task_activity_events`. Analytics tasks use typed nullable FKs (`dataset_id`, `dataset_version_id`, `dashboard_id`, `export_job_id`) enforced by composite FKs and `ck_tasks_resource_integrity` rather than unvalidated polymorphic IDs. State mutations enforce optimistic concurrency via `version_number` (`409 OPTIMISTIC_LOCK_CONFLICT`).
2. **Persistent Notifications & Idempotent Event Emission (`0011`)**: `notifications` enforces recipient workspace membership (`fk_notifications_recipient_ws_member`), optional tenant-scoped project/task composite FKs, read-state consistency (`CHECK ((NOT is_read AND read_at IS NULL) OR (is_read AND read_at IS NOT NULL))`), and deduplication via partial unique index `ix_notifications_recipient_idempotency_unique` (`(recipient_user_id, idempotency_key) WHERE idempotency_key IS NOT NULL`). `NotificationService` emits inside `TaskService` transaction boundaries using dialect-native `ON CONFLICT DO NOTHING` (`task_event:{task_id}:seq:{seq}:{type}`), always excluding the actor and verifying active recipient visibility.
3. **UTC Deadline Reminders & Worker Deployment**: `TaskReminderService.run_reminder_cycle` scans non-terminal assigned tasks in bounded batches (`TASK_REMINDER_BATCH_SIZE`) and writes idempotent `TASK_DUE_SOON` and `TASK_OVERDUE` notifications keyed by task ID, UTC due timestamp, and window/kind. Run via standalone cron/worker (`python -m app.workers.task_reminders --once` or loop mode) or enable opt-in in-process lifespan polling (`TASK_REMINDER_ENABLED=true`, default `false`).
4. **Frontend Notification Context & Polling**: `NotificationProvider` polls `/api/v1/notifications` at `VITE_NOTIFICATION_POLL_INTERVAL_MS` (`30000` default; `0` in test mode), pauses while tabs are hidden, aborts in-flight requests cleanly on unmount, and synchronizes unread badges across the sidebar, `NotificationBell` dropdown, and `/notifications` `NotificationsPage`.

---

## 7F. Operational Monitoring, Worker Reliability & Diagnostics (Task Phase 10 Active)

1. **Centralized Non-Sensitive Diagnostics (`health_service.py`, `runtime_status.py`)**: `GET /api/v1/health/diagnostics` reports `healthy`, `degraded`, or `unavailable` separately across `api`, `database`, `migrations` (live `alembic_version` vs dynamic `ScriptDirectory` head), `schema` (14 required core tables), `storage` (sanitized write/read probe without OS paths), `background_workers`, `exports` (queue status counts + `CSV_TEMP_DIR` writability + runtime counters), `task_reminder_worker` (real in-process heartbeat/failures or honest `external_or_disabled` standby), and `notifications`. `GET /api/v1/health` preserves its existing contract and embeds `diagnostics`; `GET /health/ready` gates traffic (`503`) on DB, storage, schema, or tracked migration mismatch.
2. **Structured Logging & Redaction (`logging.py`, `middleware.py`, `exceptions.py`)**: Access logs emit `request_id`, `http_method`, `route` template, `status_code`, `duration_ms`, safe resource IDs (`workspace_id`, `project_id`, `task_id`, `export_job_id`), `error_code`, and `exception_class` in both JSON and console formats. Redaction scrubs DSN credentials, `Bearer` tokens, `/shared/dashboards/...` tokens, key-value secrets (`password=`, `secret=`, `token=`, `api_key=`), and sensitive context keys (`email`, `cookie`, `credential`, `database_url`, `storage_key`, `csv_content`, `request_body`). `OperationalError`/`InterfaceError` translate cleanly to `503 DATABASE_UNAVAILABLE` and generic `SQLAlchemyError` to `500 DATABASE_ERROR` without exposing SQL or credentials.
3. **Export & Reminder Worker Reliability (`export_service.py`, `task_reminders.py`)**: Export execution uses atomic compare-and-swap claiming (`ExportRepository.claim_pending_job`: `PENDING -> PROCESSING`), skips non-pending duplicate claims, logs lifecycle duration/outcome, and runs best-effort startup stale-job recovery (`EXPORT_STALE_JOB_MINUTES`, default `30`) marking orphaned jobs `FAILED` (`EXPORT_WORKER_INTERRUPTED`) with audit records so safe retries succeed under partial unique idempotency indexes. Reminder cycles guard against in-process overlap (`_cycle_lock`), rollback/close sessions on failure, retry transient `OperationalError` once honoring `stop_event`, and track heartbeat/failure telemetry. `TASK_REMINDER_ENABLED` remains `false` by default; no external message broker is introduced.
4. **Frontend Operational Console (`HomePage.jsx`, `errorDiagnostics.js`)**: Displays live backend diagnostics across all 9 components with degraded-state alerts and remediation hints, plus a bounded in-memory ring buffer (`20` entries, no persistence/headers/bodies/query strings/tokens) of sanitized client-observed normalized API errors.

---

## 8. Identity, Authentication & Security Architecture

- **Phase 11 Authentication & Session Management (Active)**:
  - **Credentials & Hashing**: Reuses `users` (`0012_auth_and_sessions`) with Argon2id `password_hash`, lockout counters (`failed_login_attempts`, `locked_until`), `email_verified_at`, `last_login_at`, and `disabled_at`.
  - **Tokens & Server-Side Sessions**: Short-lived HS256 JWT access tokens (`sid` claim bound to `auth_sessions.id`) kept strictly in browser memory (`authTokenStore.js`), paired with SHA-256-hashed 256-bit refresh tokens inside `HttpOnly` cookies (`SameSite=Lax`, `Secure` required in production). Refresh rotation enforces single-use family tracking with reuse detection (`revoked_reason="reuse_detected"`).
  - **One-Time Flows**: `auth_one_time_tokens` stores SHA-256 hashes for single-use expiring `activation`, `invitation`, and `password_reset` tokens consumed atomically. `EmailDeliveryProvider` abstracts `none` (honest non-delivery) and `smtp` relays without logging or returning raw tokens.
  - **Bypass Removal**: `get_current_actor` (`app/api/deps.py`) authenticates strictly via Bearer JWT + live unrevoked `auth_sessions` row + active `User`. `DEV_IDENTITY_ENABLED=true` is rejected in `development`, `staging`, and `production` (`APP_ENV=test` isolated fixtures only).
  - See [docs/authentication.md](authentication.md) for configuration, CLI bootstrap, and production deployment requirements.

---

## 9. Deployment & Configuration

- All environment secrets and runtime settings live outside source code (`.env` ignored by Git; `.env.example` committed as template).
- Docker & Docker Compose orchestrate `postgres` (PostgreSQL 16), `backend` (FastAPI/Uvicorn), and `frontend` (Vite/Nginx).
- Schema evolution is strictly governed by Alembic migrations (`alembic upgrade head`).
