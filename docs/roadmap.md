# Implementation Roadmap & Phase Boundaries

## Roadmap Overview

| Phase | Scope | Status |
|---|---|---|
| Phase 1 | Project Foundation and Architecture | **Completed** |
| Phase 2 | Workspace, Project and Membership Management Backend | **Completed** |
| Phase 3 | Universal CSV Upload and Processing Engine | **Completed** |
| Phase 4 | Data Profiling, Validation and Cleaning | **Completed** |
| Phase 5 | Automatic Analytics and Intelligence Engine | **Completed** |
| Phase 6 | Automatic Dashboard Generation | **Completed** |
| Phase 7 | Advanced Dashboard Configuration and Customization | **Completed** |
| Phase 8 | Dataset Versioning and Lifecycle Management Backend | **Completed** |
| Phase 9 | Reports, Exports and Controlled Dashboard Sharing | **Completed** |
| Phase 10 | Backend Integration, Security, Reliability & Performance Hardening | **Completed** |
| Phase 11 | Frontend Foundation, Workspace, Project & Dataset Management UI | **Completed** |
| Phase 12 | Analytics Studio, Interactive Dashboard Builder, Reports, Exports & Sharing UI | **Completed** |
| Task Phases 1–9 | Team & Task Management, Employee Directory, Workload Analytics, E2E QA, In-App Notifications & Deadline Reminders | **Completed** |
| Task Phase 10 | Platform Monitoring, Background Worker Reliability & Operational Diagnostics | **Completed** |
| Phase 13 / Auth Phase 11 | Complete Authentication, Employee Identity & Secure Session Management | **Completed (Current Stage)** |

## Authentication & Secure Session Management Summary

### Implemented
- **Backend Auth & Sessions (`0012_auth_and_sessions`)**: Argon2id password hashing, account lockout, additive columns on `users`, SHA-256-hashed rotating refresh sessions (`auth_sessions`) with family reuse detection, immediate revocation on logout/reset/disable, single-use expiring tokens (`auth_one_time_tokens`) for activation/invitation/password reset, `NullEmailProvider` / `SmtpEmailProvider` abstraction, and CLI onboarding (`python -m app.cli.auth`).
- **Bypass Removal**: Removed development identity bypass from `development`, `staging`, and `production` (strictly isolated to `APP_ENV=test` fixtures).
- **Frontend Auth UI**: Login, Register, Activation, Invitation Acceptance, Forgot Password, Reset Password, in-memory token store (`authTokenStore.js`), single-flight `401` silent refresh interceptor, `AuthContext`, `ProtectedRoute`, Sign Out controls in `AppShell`, and isolated public `/shared/dashboards/:token` routes. See [docs/authentication.md](authentication.md).

## Operational Monitoring & Worker Reliability Summary (Task Phase 10)

### Implemented
- **Operational Diagnostics**: `GET /api/v1/health/diagnostics` (and additive `diagnostics` on `GET /api/v1/health`) reporting `healthy`/`degraded`/`unavailable` across 9 subsystems (`api`, `database`, `migrations`, `schema`, `storage`, `background_workers`, `exports`, `task_reminder_worker`, `notifications`), with `GET /health/ready` returning `503` on unhealthy core checks or tracked migration mismatch.
- **Structured Logging & DB Safety**: Route templates, safe resource IDs, `error_code`, `exception_class`, console context formatting, expanded secret/PII redaction, and safe `503 DATABASE_UNAVAILABLE` / `500 DATABASE_ERROR` exception handlers.
- **Worker Reliability**: Thread-safe `RuntimeStatusRegistry`, atomic export job claiming (`PENDING -> PROCESSING`), startup stale-job recovery (`EXPORT_STALE_JOB_MINUTES`), reminder overlap lock, explicit session rollback cleanup, and single transient retry on `OperationalError`. `TASK_REMINDER_ENABLED` remains `false` by default.
- **Frontend Status Console**: Upgraded `HomePage` displaying all 9 real backend subsystem checks, recovery guidance, and bounded sanitized client-side API error log (`errorDiagnostics.js`).

### Known Limitations & Deferred
- Authentication (JWT, login, registration, Argon2, refresh tokens) remains deferred to Phase 13.
- Background exports and optional in-process reminders remain single-node/process-local (no external broker introduced); multi-worker deployments should run `python -m app.workers.task_reminders --once` on an external schedule.

## Team & Task Management + Notifications Summary (Task Phases 1–9)

### Implemented
- **Task Management Backend (`0009_team_task_management`, `0010_task_optimistic_locking`)**: Workspace- and project-scoped `tasks`, `task_comments`, and immutable append-only `task_activity_events`; non-polymorphic typed analytics resource FKs (`DATASET`, `DATASET_VERSION`, `DASHBOARD`, `REPORT`); RBAC (`WorkspaceRole.OWNER`, `ProjectRole.ADMIN`/`EDITOR`/`VIEWER`); optimistic concurrency (`version_number` / `409 OPTIMISTIC_LOCK_CONFLICT`); filtering/sorting/pagination; and aggregated employee workload & summary APIs. See [backend/TEAM_TASK_MANAGEMENT.md](../backend/TEAM_TASK_MANAGEMENT.md).
- **In-App Notifications & UTC Reminder Worker (`0011_notifications`)**: Tenant-isolated persistent `notifications` table with partial unique idempotency index (`ix_notifications_recipient_idempotency_unique`), atomic event emission across `TaskService` workflows (excluding actors, filtering active authorized recipients), `/api/v1/notifications` inbox/unread/count/mark-read APIs, and idempotent reminder service + standalone CLI worker (`python -m app.workers.task_reminders`) with optional opt-in lifespan thread (`TASK_REMINDER_ENABLED=false` default).
- **Team & Tasks Frontend + Notification Center**: Team Overview (`/tasks`), Workspace Employees Directory & Detail (`/team/employees`, `/team/employees/:employeeId`), All Tasks & Kanban Board (`/tasks/all`), Employee Workload (`/tasks/workload`), Review Queue (`/tasks/review`), My Tasks (`/tasks/my`), Task Detail (`/tasks/:taskId`), project-scoped task routes, configurable topbar `NotificationBell` polling (`VITE_NOTIFICATION_POLL_INTERVAL_MS`), and dedicated `/notifications` Notification Center.
- **Verification & Accessibility**: Accessible modals (`useModalAccessibility`), sticky horizontal-scroll Workload table indicators, skip-to-content navigation, and live Playwright E2E coverage (`frontend/e2e/team-task-e2e.spec.js`) across Desktop (`1440×900`), Tablet (`768×1024`), and Mobile (`390×844`).

### Explicitly Deferred
- Login, registration, password hashing, JWT access tokens, refresh token rotation, and user-account auth UI (Phase 13).
- External email, SMS, or push notification channels.

## Phase 12 Scope Summary

### Implemented in Phase 12
- **Analytics Studio & Recommendations UI (`AnalyticsStudioPage`, `AnalyticsResultView`, `FilterBuilder`)**: Dataset version & completed cleaning-run selection, schema & column-role classification overview (including identifier exclusion notices), automatic analytics recommendations (`POST /analytics/auto`) with click-to-run deep links, all 8 manual analytical engines (`numeric`, `categorical`, `aggregate`, `trend`, `correlation`, `distribution`, `outliers`, `relationships`), allowlisted AST predicate filter builder, Chart.js result visualizations, and persisted analysis history lookup.
- **Dashboard Management, Interactive Builder & Viewer (`DashboardsPage`, `DashboardDetailPage`, `DashboardBuilderPage`, `DashboardViewerPage`, `WidgetRenderer`, `WidgetConfigForm`)**: Listing/search/status filtering, auto-recommendation preview & generation, duplicate/archive/publish/unpublish/revision inspection workflows, Phase 7 builder discovery (`builder/datasets`, `dashboard-fields`, `theme-presets`), unified renderer & editor for all 12 widget types (`kpi`, `table`, `bar`, `line`, `area`, `pie`, `donut`, `histogram`, `scatter`, `heatmap`, `quality`, `text`), responsive layout validation/saving, preset & custom hex token themes, shared filter mapping & validation, acyclic interactions editor + click cross-filtering/drill-down, and `409 OPTIMISTIC_LOCK_CONFLICT` preservation of unsaved local edits.
- **Reports, Exports, Sharing & Isolated Public Viewer (`ReportsPage`, `DashboardSharingPage`, `PublicSharedDashboardPage`)**: Dataset (`dataset_rows`, `raw_original`, and all 11 `analytical_report` types) & Dashboard snapshot exports across CSV/XLSX/PDF, non-persisting `/exports/preview` estimator, job status polling/cancellation/binary download/expired cleanup, ADMIN audit event viewer, revocable one-time capability link creation (with zero raw token storage in web storage), and isolated unauthenticated public viewer routes (`/shared/dashboards/:token` & `/shared/:token`).
- **Sidebar & Navigation Activation**: Enabled `Analytics`, `Dashboards`, and `Reports` in `AppShell`, project quick links in `ProjectDetailPage`, and Analytics/Export shortcuts in `DatasetWorkspacePage`.

### Explicitly Deferred
- Login, registration, password hashing, JWTs, refresh token rotation, and user-account management auth screens (Phase 13).

## Phase 11 Scope Summary

### Implemented in Phase 11
- **Application Shell, Design System & API Client**: Upgraded `AppShell`, responsive mobile slide-over sidebar, topbar workspace switcher, accessible `ConfirmDialog`, `DataTable`, `SearchFilterBar`, `PaginationControls`, `Breadcrumbs`, `PageHeader`, `StatCard`, `StatusBadge` (with symbol + color accessibility), `ToastProvider`/`ToastContainer`, lazy route splitting, and centralized Axios client with `AbortController` request cancellation, multipart upload handling, binary download support, and normalized error handling (`401`/`403`/`404`/`409`/`413`/`422`/`500`/network/timeout).
- **Workspace & Project Management UI**: Full listing, searching, sorting, pagination, creation, editing, workspace-member & project-member tables, project archival/restoration with confirmation dialogs, and automatic workspace-switch state clearing (`workspaceEpoch`) so stale tenant data is never rendered across workspace switches.
- **CSV Upload & Dataset Management UI**: Drag-and-drop/file picker CSV workflow with client pre-checks, authoritative backend `/datasets/preview` diagnostics (encoding, delimiter, header flag, inferred types, warnings, sample rows), explicit confirmation checkbox, upload progress telemetry, dataset search/sort/pagination, and 9-tab `DatasetWorkspacePage`.
- **Profiling, Quality, Cleaning, Versioning & Lineage UI**: DuckDB dataset profile & column detail inspector with Chart.js type/severity charts, filterable data quality findings, ordered non-destructive cleaning pipeline builder (preview + confirmation + derived artifact history + sample row inspection), dataset version promotion/rollback/archive workflows with `expected_lifecycle_revision` and validation failure display, version diffing (`structural_diff`, `statistics_diff`, `quality_diff`, candidate renames), custom SVG `LineageGraph`, protected dataset deletion dependency inspector, and lifecycle audit log viewer.

### Explicitly Deferred
- Login, registration, password hashing, JWTs, refresh token rotation, and user-account auth UI.
- Analytics, Dashboard generation/builder, Report export, and Public Sharing screens (marked as Planned destinations in navigation; deferred to Phase 12).
