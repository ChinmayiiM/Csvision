# Team & Task Management Backend Documentation

Backend handover and integration reference for the **Team & Task Management** module (`D:\Analytics\backend`), completing Backend Phases 1–3 on top of the Csvision – Multi-Project CSV & Workflow Platform.

---

## 1. Architecture & Data Model

The module reuses existing `User`, `Workspace`, `WorkspaceMembership`, `Project`, `ProjectMembership`, `Dataset`, `DatasetVersion`, `Dashboard`, and `ExportJob` records without duplicating identity or tenant tables.

### Tables (`0009_team_task_management` + `0010_task_optimistic_locking`)

1. **`tasks`** ([app/models/task.py](app/models/task.py))
   - Scoped via `workspace_id` (`workspaces.id`, `ON DELETE RESTRICT`) and nullable `project_id` with composite FK `fk_tasks_workspace_project` -> `projects(workspace_id, id)`.
   - Assigned via nullable `assignee_id` (`users.id`) + composite FK `fk_tasks_assignee_workspace_member` -> `workspace_memberships(workspace_id, user_id)`.
   - **Non-Polymorphic Analytics Resource Integrity**:
     - API exposes `resource_type` (`DATASET`, `DATASET_VERSION`, `DASHBOARD`, `REPORT`) and `resource_id`.
     - Persisted alongside typed nullable FKs (`dataset_id`, `dataset_version_id`, `dashboard_id`, `export_job_id`) protected by composite tenant FKs (`fk_tasks_resource_dataset`, `fk_tasks_resource_dataset_version`, `fk_tasks_resource_dashboard`, `export_jobs.id`) and DB constraint `ck_tasks_resource_integrity`.
     - `ANALYTICS` tasks require a non-null `project_id`, `resource_type`, and `resource_id` (`ck_tasks_analytics_requires_resource`).
   - **Workflow, Audit & Concurrency Columns**:
     - `task_type` (`GENERAL` | `ANALYTICS`), `priority` (`LOW` | `MEDIUM` | `HIGH` | `URGENT`), `status` (`PENDING` | `IN_PROGRESS` | `SUBMITTED` | `APPROVED` | `REJECTED` | `CANCELLED`), `progress_percent` (`0..100`), `version_number` (`>= 1`, default `1`).
     - `submitted_by`, `submitted_at`, `submission_note`, `reviewer_id`, `reviewed_at`, `review_note`, `rejection_reason`, `cancelled_by`, `cancelled_at`, `cancellation_reason`, timezone-aware `due_at`, `started_at`.
     - DB constraints `ck_tasks_rejection_reason`, `ck_tasks_non_self_review`, `ck_tasks_version_positive`, and `ck_tasks_progress_range`.
2. **`task_comments`** ([app/models/task_comment.py](app/models/task_comment.py))
   - Tenant composite FK `fk_task_comments_tenant_task` -> `tasks(workspace_id, id)`, `author_id` (`users.id`), `body`, optional `progress_percent` (`0..100`), `edited_at`, timestamps.
3. **`task_activity_events`** ([app/models/task_activity_event.py](app/models/task_activity_event.py))
   - Append-only immutable trail keyed by `(task_id, sequence_number)` (`uq_task_events_sequence`), `event_type`, `from_status`, `to_status`, `actor_id`, JSON `details`, and UTC `created_at`.

---

## 2. Role & Permission Rules

Integrated directly into [app/services/permission_service.py](app/services/permission_service.py):
- `WorkspacePermission.MANAGE_TASKS`: granted to `WorkspaceRole.OWNER` only.
- `ProjectPermission.MANAGE_TASKS`: granted to `ProjectRole.ADMIN` (and Workspace `OWNER` via `effective_project_role`) on **active** projects only (blocked on `ARCHIVED` projects).

| Capability | Workspace OWNER | Project ADMIN | Project EDITOR | Project VIEWER | Workspace MEMBER (no project) |
|---|---|---|---|---|---|
| Create / edit / assign / reassign / change priority or deadline / cancel | Yes | Yes (project tasks) | No (`403`) | No (`403`) | No (`403`) |
| Start / rework / update progress / submit **assigned** task | Yes (if assignee) | Yes (if assignee) | Yes (if assignee) | Yes (if assignee) | Yes (if assigned ws task) |
| Approve or reject submission | Yes (not self) | Yes (not self) | No (`403`) | No (`403`) | No (`403`) |
| Comment on accessible task | Yes | Yes | Yes | Yes | Yes (if assignee) |
| Set `progress_percent` on comment | Only if assignee | Only if assignee | Only if assignee | Only if assignee | Only if assignee |
| Edit own comment (`author_id == actor`) | Yes | Yes | Yes | Yes | Yes |
| Edit another user's comment | No (`403`) | No (`403`) | No (`403`) | No (`403`) | No (`403`) |
| Inspect full team workload | Yes | Yes (project) | Self only | Self only | Self only |

Additional invariants:
- Assignees must have `UserStatus.ACTIVE`, an `ACTIVE` `WorkspaceMembership`, and (for project tasks) an `ACTIVE` `ProjectMembership` (or be an active `WorkspaceRole.OWNER` without a suspended project membership).
- Self-approval and self-rejection (`actor.user_id == task.assignee_id` or `actor.user_id == task.submitted_by`) always return `403 Forbidden`.
- All request DTOs use `ConfigDict(extra="forbid")` to reject forged ownership fields (`created_by`, `reviewer_id`, `author_id`, `workspace_id`, `version_number`) with `422`.
- Role/ownership checks run before `expected_version` / terminal state checks to prevent state or version oracle leaks.

---

## 3. Task Lifecycle State Machine

```text
PENDING ──(assignee)──▶ IN_PROGRESS ──(assignee)──▶ SUBMITTED ──(reviewer != assignee/submitter)──▶ APPROVED [terminal]
   │                        ▲                         │                                               │
   │                        │                         └──────────(reviewer, mandatory reason)────────▶ REJECTED
   │                        └──────────────────────────(assignee rework, clears prior review)───────────┘
   └──(admin, any non-terminal state)─────────────────────────────────────────────────────────────────▶ CANCELLED [terminal]
```

- `APPROVED` and `CANCELLED` tasks have `is_active = false`, are excluded from `is_overdue`, and reject further edits, assignments, priority/deadline changes, cancellations, or backward transitions (`409 Conflict`).
- Repeating `submit` while already `SUBMITTED` returns `409 Conflict` (`TASK_ALREADY_SUBMITTED`).
- Repeating `reject` while already `REJECTED` returns `409 Conflict` (`TASK_ALREADY_REVIEWED`); attempting to `approve` a `REJECTED` task without rework returns `422 ValidationError`.
- Repeating an identical assignment (`assign` to current `assignee_id`) or identical priority/deadline preserves idempotency without emitting duplicate activity events.

---

## 4. API Endpoints & Examples (`/api/v1`)

### Workspace & Project Task Queues, Overdue & Member Views
- `POST /api/v1/workspaces/{workspace_id}/tasks`
- `GET /api/v1/workspaces/{workspace_id}/tasks`
- `GET /api/v1/workspaces/{workspace_id}/tasks/overdue`
- `GET /api/v1/workspaces/{workspace_id}/tasks/summary`
- `GET /api/v1/workspaces/{workspace_id}/tasks/workload`
- `GET /api/v1/workspaces/{workspace_id}/members/{user_id}/tasks`
- `GET /api/v1/workspaces/{workspace_id}/members/{user_id}/workload`
- `POST /api/v1/projects/{project_id}/tasks`
- `GET /api/v1/projects/{project_id}/tasks`
- `GET /api/v1/projects/{project_id}/tasks/overdue`
- `GET /api/v1/projects/{project_id}/tasks/summary`
- `GET /api/v1/projects/{project_id}/tasks/workload`
- `GET /api/v1/projects/{project_id}/members/{user_id}/tasks`
- `GET /api/v1/projects/{project_id}/members/{user_id}/workload`

Supported listing filters (`limit` `1..100`, `offset >= 0`):
- `project_id` (workspace routes), `assignee_id`, `created_by`, `status`, `priority`, `task_type`, `due_after`, `due_before`, `created_after`, `created_before`, `overdue_only`, `due_soon_only`, `due_soon_hours` (`1..720`, default `48`), `active_only`, `search`.
- Sorting (`sort_by`): `created_at`, `updated_at`, `due_at` (`NULLS LAST` across SQLite/PostgreSQL), `priority` (semantic `LOW -> MEDIUM -> HIGH -> URGENT`), `status` (semantic workflow order), `progress`, `title`; `sort_order`: `asc` | `desc`.
- All query/body datetimes require explicit timezone offset or `Z` and normalize to UTC (`422` otherwise).

### Task Operations, Comments & Activity
- `GET /api/v1/tasks/{task_id}`
- `PATCH /api/v1/tasks/{task_id}`
- `PATCH /api/v1/tasks/{task_id}/assign`
- `PATCH /api/v1/tasks/{task_id}/priority`
- `PATCH /api/v1/tasks/{task_id}/deadline`
- `PATCH /api/v1/tasks/{task_id}/progress`
- `PATCH /api/v1/tasks/{task_id}/status`
- `POST /api/v1/tasks/{task_id}/submit`
- `POST /api/v1/tasks/{task_id}/review`
- `POST /api/v1/tasks/{task_id}/approve`
- `POST /api/v1/tasks/{task_id}/reject`
- `POST /api/v1/tasks/{task_id}/cancel`
- `POST /api/v1/tasks/{task_id}/comments`
- `GET /api/v1/tasks/{task_id}/comments`
- `PATCH /api/v1/tasks/{task_id}/comments/{comment_id}`
- `GET /api/v1/tasks/{task_id}/activity` (supports `event_type`, `sort_order`, `limit`, `offset`)

#### Request & Response Examples

**Create Project Analytics Task (`POST /api/v1/projects/{project_id}/tasks`)**:
```json
{
  "title": "Validate Q4 revenue anomalies",
  "description": "Inspect outlier report on active cleaned version.",
  "task_type": "ANALYTICS",
  "priority": "HIGH",
  "assignee_id": "22222222-2222-2222-2222-222222222222",
  "due_at": "2026-12-31T18:00:00Z",
  "resource_type": "DATASET",
  "resource_id": "11111111-1111-1111-1111-111111111111"
}
```

**Update Assignee Progress (`PATCH /api/v1/tasks/{task_id}/progress`)**:
```json
{
  "progress_percent": 75,
  "note": "Verified missing-value handling across regional partitions.",
  "expected_version": 2
}
```

**Reject Submission (`POST /api/v1/tasks/{task_id}/reject`)**:
```json
{
  "rejection_reason": "Add percentile summary for inactive regions.",
  "review_note": "See comment #2 for column filter settings.",
  "expected_version": 4
}
```

**Workload Summary Response (`GET /api/v1/projects/{project_id}/tasks/workload`)**:
```json
{
  "items": [
    {
      "user_id": "22222222-2222-2222-2222-222222222222",
      "email": "analyst@example.com",
      "full_name": "Data Analyst",
      "user_status": "active",
      "workspace_role": "member",
      "workspace_membership_status": "active",
      "project_role": "editor",
      "project_membership_status": "active",
      "total_assigned_tasks": 3,
      "pending_tasks": 0,
      "in_progress_tasks": 1,
      "submitted_tasks": 0,
      "approved_tasks": 1,
      "rejected_tasks": 0,
      "cancelled_tasks": 1,
      "active_tasks": 1,
      "overdue_tasks": 0,
      "due_soon_tasks": 1,
      "completion_percentage": 50.0
    }
  ],
  "meta": { "total": 1, "limit": 50, "offset": 0 },
  "workspace_id": "...",
  "project_id": "...",
  "scope": "project",
  "summary": {
    "total_tasks": 3,
    "assigned_tasks": 3,
    "unassigned_tasks": 0,
    "pending_tasks": 0,
    "in_progress_tasks": 1,
    "submitted_tasks": 0,
    "approved_tasks": 1,
    "rejected_tasks": 0,
    "cancelled_tasks": 1,
    "active_tasks": 1,
    "overdue_tasks": 0,
    "due_soon_tasks": 1,
    "due_soon_window_hours": 48,
    "completion_percentage": 50.0,
    "as_of": "2026-12-21T12:00:00Z"
  },
  "due_soon_window_hours": 48,
  "as_of": "2026-12-21T12:00:00Z"
}
```

---

## 5. Optimistic Concurrency & Query Performance

- **Optimistic Locking**: Every task record maintains `version_number` (`>= 1`). All mutations accept `expected_version` and execute an atomic database compare-and-swap via `TaskRepository.compare_and_bump_version` (`WHERE id = :id AND version_number = :prev [AND status = :expected_status]`). Stale versions and concurrent submission/review races fail with `409 Conflict` and `"code": "OPTIMISTIC_LOCK_CONFLICT"`.
- **Bounded Constant-Query Patterns**:
  - `list_tasks` uses `selectinload` batching for `assignee`, `creator`, `submitter`, and `reviewer`.
  - `get_summary_counts` and `get_employee_workload_map` run single SQL `COUNT` / `SUM(CASE ...)` aggregates filtered by paginated member IDs; zero per-employee or per-task N+1 loops occur.

---

## 6. Migrations (`0009` & `0010`)

- Head revision: `0010_task_optimistic_locking` (28 chars, fits PostgreSQL `alembic_version.version_num VARCHAR(32)`).
- Pre-migration check before running against PostgreSQL: ensure `backend/.env` points to your intended database, then run:

```powershell
cd D:\Analytics\backend
.\.venv\Scripts\python.exe -m alembic heads
.\.venv\Scripts\python.exe -m alembic upgrade head
```

Offline PostgreSQL DDL generation:
```powershell
.\.venv\Scripts\python.exe -m alembic -x db_url=postgresql+psycopg://offline:offline@localhost:5432/offline upgrade 0008_reports_exports_and_sharing:0010_task_optimistic_locking --sql
```

---

## 7. Authentication Boundary & Deferred Notification Decision

- **Authentication Deferred**: [app/core/identity.py](app/core/identity.py) resolves unauthenticated HTTP requests in `development`/`test` to a single configured fixed identity (`DEV_IDENTITY_EMAIL`) and rejects unauthenticated requests with `401 Unauthorized` when `APP_ENV=production` or `staging`. Real multi-employee HTTP separation awaits the future JWT authentication phase; until then, RBAC rules are enforced in `TaskService` against `ActorIdentity` and tested via FastAPI `dependency_overrides[get_current_actor]`.
- **Notifications Deferred**: The platform currently has no reusable user-notification delivery service or user inbox preferences. Adding an isolated unauthenticated notification table would duplicate `TaskActivityEvent` before multi-user authentication exists. All assignment, deadline, submission, review, rejection, and comment events are persisted immutably in `task_activity_events`, while `/tasks/overdue`, `due_soon_only`, and `/tasks/summary` expose due-soon and overdue counts directly.

---

## 8. Phase 5 PostgreSQL 16 Integration, Backup & Live Verification Results

### Database & Migration State
- **Configured Database Target**: `postgresql+psycopg2://localhost:5432/analytics_platform` (`public` schema, PostgreSQL 16.15, no `DATABASE_URL` environment override; `APP_ENV=development`, `DEV_IDENTITY_EMAIL=dev.owner@local.analytics.internal`).
- **Pre-Check Backup**: Created custom-format dump at `D:\Analytics_backups\analytics_platform_20261221_122626Z.dump` (`149,301` bytes) via `pg_dump -Fc` and verified with `pg_restore --list` (`308` TOC entries including `tasks`, `task_comments`, `task_activity_events`, `workspaces`, `datasets`, and `alembic_version`).
- **Applied Migrations**: Both `0009_team_task_management` and `0010_task_optimistic_locking` are applied in `alembic_version`; `alembic current` and `alembic heads` match (`0010_task_optimistic_locking (head)`), and `alembic check` reported `No new upgrade operations detected.`
- **Verified Schema Objects**:
  - `tasks` (`33` columns including `version_number`, `12` foreign keys, `20` indexes/unique constraints including `uq_tasks_tenant_ids`, `6` check constraints including `ck_tasks_analytics_requires_resource`, `ck_tasks_non_self_review`, `ck_tasks_progress_range`, `ck_tasks_rejection_reason`, `ck_tasks_resource_integrity`, `ck_tasks_version_positive`).
  - `task_comments` (`9` columns, `2` foreign keys including `fk_task_comments_tenant_task`, `4` indexes, `1` check constraint `ck_task_comments_progress_range`).
  - `task_activity_events` (`11` columns, `2` foreign keys, `9` indexes/unique constraints including `uq_task_events_sequence`).
- **Existing Data Preservation**: Pre-existing baseline counts (`1` workspace, `1` user, `1` workspace membership, `1` project, `1` project membership, `1` dataset, `1` dataset version, `1` dashboard, `1` export job, `2` tasks, `0` task comments, `4` task activity events) matched identically before and after temporary isolated verification records were created and cleaned up.

### Verified Backend, Workflow & Vite Proxy Integration
- **Live HTTP Verification (`http://127.0.0.1:8000`)**:
  - Verified HTTP `200 OK` across existing workspace/project task, summary, workload, overdue, member task/workload, detail, comments, activity, and dataset routes, plus CORS preflight `OPTIONS` (`Access-Control-Allow-Origin: http://localhost:5173`).
  - Verified live HTTP task creation (`GENERAL` workspace task + `ANALYTICS` project task linked to dataset and dashboard), archived/missing/cross-workspace resource rejections (`409 CONFLICT` / `404`), archived project task block (`403`), task detail/update/priority/deadline/assign/reassign/filter/sort/pagination, status/progress updates, comment create/edit, activity timeline, `409 CONFLICT` (`details.code = OPTIMISTIC_LOCK_CONFLICT`), submission, self-review `403 FORBIDDEN`, and task cancellation.
- **Controlled Two-Actor Lifecycle & Adversarial RBAC on PostgreSQL 16**:
  - Exercised full workflow against PostgreSQL 16 using an isolated workspace, project, editor assignee, viewer, and outsider workspace owner: create -> assign -> start (`IN_PROGRESS`) -> progress update (`45%`) -> comment -> submit -> reject with mandatory reason (`422` on blank reason, `200` on valid reason) -> resume rework (`IN_PROGRESS`) -> progress update (`90%`) -> resubmit -> approve (`APPROVED`, terminal) -> activity timeline + `100%` completion workload summary verification.
  - Verified cross-workspace denial, `VIEWER` mutation `403` and `workspace_member_self` workload scoping, and non-author comment edit `403`.
- **Vite Dev Server & Proxy Check (`http://localhost:5173`)**:
  - Confirmed HTTP `200 OK` for all `10` Team & Task routes (`/tasks`, `/tasks/all`, `/tasks/my`, `/tasks/workload`, `/tasks/review`, `/tasks/{task_id}`, `/projects/{project_id}/tasks`, `/projects/{project_id}/tasks/overview`, `/projects/{project_id}/tasks/workload`, `/projects/{project_id}/tasks/review`) plus `/projects/{project_id}/analytics`, and confirmed HTTP `200 OK` across `10` proxied `/api/v1/...` endpoints through Vite -> FastAPI -> PostgreSQL 16.

### Phase 5 Historical Regression Check
- **Backend (Phase 5)**: `pytest` (`157` passing test cases), `ruff check .` (`All checks passed`), `ruff format --check .` (`188 files already formatted`).
- **Frontend (Phase 5)**: `npx eslint src --max-warnings 0` (exit `0`), Vitest (`13 test files passed, 53 tests passed` with `react-chartjs-2` mocked), `vite build` (`182 modules transformed`).
- *(Superseded below by Section 9 covering live Playwright Chromium E2E, Employee Directory, UX polish, accessibility, and Phase 8 final regression verification.)*

---

## 9. Final Feature Status, Live Browser Verification & Accessibility Results (Phases 6–8)

### Final Feature Status
- **Backend (Phases 1–3 & 5)**: Complete and verified on PostgreSQL 16 (`alembic` head `0010_task_optimistic_locking`), including task CRUD, workspace/project scoping, RBAC (`WorkspaceRole.OWNER`, `ProjectRole.ADMIN`/`EDITOR`/`VIEWER`), employee directory & aggregated workload analytics, immutable `task_activity_events`, `task_comments`, optimistic locking (`version_number` / `409 OPTIMISTIC_LOCK_CONFLICT`), and typed analytics resource bindings.
- **Frontend (Phases 4, 6, 7, 8)**: Complete and verified across Team Overview (`/tasks`), Workspace Employees Directory & Detail (`/team/employees`, `/team/employees/:employeeId`), All Tasks & Kanban Board (`/tasks/all`), Employee Workload (`/tasks/workload`), Review Queue (`/tasks/review`), My Tasks (`/tasks/my`), Task Detail (`/tasks/:taskId`), and project-scoped routes (`/projects/:projectId/tasks*`).
- **UX, Consistency & Reliability Hardening (Phase 8)**:
  - Upgraded `DataTable` and `EmployeeWorkloadPage` (`table-workload`) with sensible column minimum widths, non-wrapping headers, sticky `Employee` and `Tasks` (`Inspect Tasks`) columns on tablet/desktop (`>= 768px`), keyboard-focusable scrollable wrapper, and live `ResizeObserver` horizontal scroll indicators.
  - Standardized `StatusBadge` role pills (`owner`, `admin`, `editor`, `viewer`, `member`), `Unassigned` visual badges, dynamic `Assign Task` / `Reassign Task` labels, `+ Create Task` buttons, and actionable empty states with `Reset Filters` / navigation links.
  - Enforced shared active/eligible member filtering (`isEligibleActiveMember` / `getEligibleActiveMembers`) so suspended or inactive users cannot be assigned tasks in `TaskCreateModal`, `TaskAssignModal`, `TaskDetailPage`, or `EmployeesPage`.
  - Added `ConfirmDialog` safeguards for destructive clearing actions (`Remove Task Assignee`, `Clear Task Deadline`) alongside existing `Cancel Task` confirmation.
  - Prevented stale intermediate fetches and cross-workspace filter/selection leakage (`project_id`, `assignee_id`, `?member=`) on workspace switches via `useWorkspaceSwitchReset` while preserving initial deep-link parameters.

### Live Browser Verification Coverage (`@playwright/test`)
- **Automated Setup**: Isolated Playwright Chromium (`chromium-1260`, headless `Desktop Chrome` context, `workers: 1`), configured in `frontend/playwright.config.js` (`baseURL: http://localhost:5173`, `test:e2e` script), excluded from Vitest in `frontend/vite.config.js`.
- **Viewports Verified**: Desktop (`1440×900`), Tablet (`768×1024`), and Mobile (`390×844`) across `/tasks`, `/team/employees`, `/tasks/all`, `/tasks/workload`, and `/tasks/review` with zero uncaught `pageerror`s, zero HTTP `5xx` responses, and page overflow `<= 2px`.
- **Verified Live Flows (5/5 Playwright E2E scenarios passing against PostgreSQL 16)**:
  1. Employee Directory pagination (23 seeded members), `suspended` / `role` / `project` / search filters, suspended-member exclusion, modal `Escape` focus restoration, and Employee Detail panel.
  2. Team Overview metrics, unassigned task assignment, non-assignee `403` enforcement, unassign `ConfirmDialog` guard, `GENERAL` task creation, table/profile verification, and reassignment.
  3. Complete lifecycle (`My Tasks` start/progress/comment/submit -> `409` optimistic lock recovery -> Review Queue self-approval `403` -> reject with mandatory reason -> teammate rework & resubmit -> approve -> `Approved History`), sticky `Inspect Tasks` bounding box + navigation on `EmployeeWorkloadPage`, Chart.js canvas, and project-scoped routes.
  4. Cross-workspace isolation (`ws_a` <-> `ws_b`), clean `?member=` reset without `404`, browser back/forward history, direct reload, and direct `404` task recovery navigation.
  5. Desktop/Tablet/Mobile responsive layout, mobile sidebar drawer toggle, modal viewport fit, and mobile horizontal-scroll cue on Workload.

### Accessibility Verification Results
- Shared `useModalAccessibility` hook applied across `ConfirmDialog`, `TaskCreateModal`, and `TaskAssignModal` for focus initialization, `Tab` / `Shift+Tab` focus trapping, `Escape` dismissal, and trigger focus restoration.
- Skip-to-main-content link (`.skip-to-content-link`) and focusable `<main id="main-content">` plus mobile drawer `Escape` closing and focus restoration in `AppShell`.
- Permanently mounted `aria-live="polite"` toast container (`ToastContainer`), `aria-sort` on sortable `DataTable` headers, `<caption className="visually-hidden">` and `<th scope="col">` semantics, accessible names on progress bars and `Inspect Tasks` links, `aria-invalid` form validation flags, and WCAG AA contrast fix (`text-white` replacing `text-white-50`) on active Review Queue list items.

### Final Phase 8 Regression Totals
- **Playwright E2E (`npx playwright test`)**: `5 passed (53.4s)`, `0` failed, `0` skipped, backed by baseline-verified PostgreSQL cleanup (`e2e_seed_manager.py cleanup`).
- **Frontend ESLint (`npx eslint src --max-warnings 0`)**: passed (`0` errors, `0` warnings).
- **Frontend Unit/Integration Tests (`npx vitest run --no-file-parallelism`)**: `14 test files passed`, `65 tests passed`, `0` failed.
- **Frontend Production Build (`npm run build`)**: `186 modules transformed`, exit code `0`.
- **Backend Verification**: `ruff check .` (`All checks passed!`), `ruff format --check .` (`188 files already formatted`), `pytest -q` (`157` passing test cases, `[100%]`, exit code `0`).

### Authentication Deferral, Identity Restrictions & Remaining Limitations
- **Authentication Remains Deferred**: No login, registration, password hashing, JWT issuance, or refresh-token flows have been introduced yet (reserved for the upcoming dedicated authentication phase).
- **Known Fixed Development Identity Restrictions**: All browser HTTP requests execute under the single configured development `OWNER` identity (`DEV_IDENTITY_EMAIL=dev.owner@local.analytics.internal` in development; blocked with `401 Unauthorized` in `staging`/`production`). True multi-employee HTTP session switching (`EDITOR` / `VIEWER` logins) cannot be exercised through UI authentication yet; multi-actor rework and concurrent optimistic-lock version bumps in E2E are driven via controlled PostgreSQL helpers, while role-based backend invariants remain verified by FastAPI unit/integration suites (`dependency_overrides`) and frontend mock suites.
- **Non-Team Notification System**: Real-time push/email notifications remain deferred (`task_activity_events` and `/tasks/overdue` / `/tasks/summary` serve synchronous activity and due-soon visibility).
- **Windows Vitest Runner**: Vitest in this Windows environment uses `--no-file-parallelism` (`npm run test` or explicit CLI flag) to avoid worker-pool transform starvation across JSDOM suites.

---

## 10. In-App Notifications, Deadline Reminders & Release Verification (Task Phase 9)

### Notification Data Model (`0011_notifications`)
- **`notifications`** ([app/models/notification.py](app/models/notification.py)) extends the existing identity, workspace, project, and task schema without duplicating tenant or user tables:
  - Columns: `id` (UUID PK), `recipient_user_id` (`users.id`, `ON DELETE RESTRICT`), `workspace_id` (`workspaces.id`, `ON DELETE RESTRICT`), nullable `project_id`, nullable `task_id`, `notification_type` (`NotificationType`, length `48`, non-native enum), `title` (`VARCHAR(200)`), `message` (`TEXT`), `is_read` (`BOOLEAN`, default `false`), `read_at` (`TIMESTAMPTZ`), `metadata` (mapped to `metadata_json`, JSON), `idempotency_key` (`VARCHAR(180)`), `created_at`, `updated_at`.
  - Composite tenant FKs: `fk_notifications_recipient_ws_member` -> `workspace_memberships(workspace_id, user_id)`, `fk_notifications_workspace_project` -> `projects(workspace_id, id)`, `fk_notifications_workspace_task` -> `tasks(workspace_id, id)`.
  - Check constraint: `(NOT is_read AND read_at IS NULL) OR (is_read AND read_at IS NOT NULL)` (declared as `ck_notifications_read_consistency`; rendered as `ck_notifications_ck_notifications_read_consistency` in PostgreSQL DDL due to the SQLAlchemy naming convention prefix).
  - Partial unique index: `ix_notifications_recipient_idempotency_unique` on `(recipient_user_id, idempotency_key) WHERE idempotency_key IS NOT NULL`.
  - Query indexes: `ix_notifications_recipient_read_created`, `ix_notifications_recipient_ws_read_created`, `ix_notifications_recipient_type_created`, and `ix_notifications_ws_task_type`.
- **Supported `NotificationType` values (`11`)**: `TASK_ASSIGNED`, `TASK_REASSIGNED`, `TASK_UNASSIGNED`, `TASK_SUBMITTED`, `TASK_APPROVED`, `TASK_REJECTED`, `TASK_COMMENT_ADDED`, `TASK_DEADLINE_CHANGED`, `TASK_CANCELLED`, `TASK_DUE_SOON`, `TASK_OVERDUE`.

### Workflow Event Triggers, Recipients & Idempotency
- Integrated directly into existing `TaskService` transaction boundaries ([app/services/notification_service.py](app/services/notification_service.py)) using dialect-native `INSERT ... ON CONFLICT DO NOTHING` (`NotificationRepository.create_if_absent`). Transaction rollbacks never leave orphaned notifications, and duplicate retries never create duplicate records.
- Event idempotency key format: `task_event:{task_id}:seq:{sequence_number}:{notification_type}` (with `:new`/`:prev` suffixes on reassignment).
- Actors are **always excluded** from notifications for their own actions; all recipients are filtered to active users in active workspace memberships with valid task visibility:
  - `TASK_ASSIGNED` / `TASK_UNASSIGNED`: new or previous assignee.
  - `TASK_REASSIGNED`: new assignee (`:new`) and previous assignee (`:prev`).
  - `TASK_SUBMITTED`: active reviewer pool (Workspace `OWNER`s + active Project `ADMIN`s excluding actor/assignee/submitter).
  - `TASK_APPROVED` / `TASK_REJECTED`: assignee and submitter.
  - `TASK_COMMENT_ADDED`: task participants (assignee, creator, submitter, reviewer, prior commenters, prior activity actors) with active task visibility.
  - `TASK_DEADLINE_CHANGED` / `TASK_CANCELLED`: assignee (and relevant participants per `NotificationService`).

### Notification API Endpoints (`/api/v1/notifications`)
- `GET /api/v1/notifications`: Paginated recipient inbox (`workspace_id`, `notification_type`, `unread_only`, `is_read`, `limit` `1..100`, `offset` `0..1_000_000`), returning `items`, `meta`, and `unread_count`. Rejects `unread_only=true` combined with `is_read=true` (`422`).
- `GET /api/v1/notifications/unread`: Paginated unread inbox for the current actor.
- `GET /api/v1/notifications/unread-count`: Compact `{ unread_count, workspace_id }` payload for topbar bell polling.
- `POST /api/v1/notifications/{notification_id}/read`: Idempotent single-notification read acknowledgment enforcing strict recipient ownership and active workspace access.
- `POST /api/v1/notifications/read-all`: Idempotent bulk read acknowledgment supporting optional `workspace_id` and `notification_type` filters via query or body (rejecting conflicting values).

### UTC Task Deadline Reminder Scheduler & CLI Worker
- Implemented in [app/services/task_reminder_service.py](app/services/task_reminder_service.py) and [app/workers/task_reminders.py](app/workers/task_reminders.py).
- Scans non-terminal (`status NOT IN ('APPROVED', 'CANCELLED')`), assigned, active-workspace/active-project tasks with non-null `due_at` in batches (`TASK_REMINDER_BATCH_SIZE`, default `200`, bounds `10..2000`).
- Reminder idempotency keys:
  - Upcoming deadline: `reminder:task:{task_id}:due:{due_iso}:upcoming:{matched_window}h`
  - Overdue task: `reminder:task:{task_id}:due:{due_iso}:overdue`
- **Configuration** (`backend/.env` / `.env.example`):
  - `TASK_REMINDER_ENABLED=false` (opt-in in-process FastAPI lifespan daemon thread in `app/main.py`; disabled by default so multi-worker deployments can use an external scheduler)
  - `TASK_REMINDER_INTERVAL_SECONDS=300`
  - `TASK_REMINDER_UPCOMING_WINDOWS_HOURS=24,2` (parsed into unique sorted ints, `1..720`)
  - `TASK_REMINDER_OVERDUE_ENABLED=true`
  - `TASK_REMINDER_BATCH_SIZE=200`
- **Standalone Worker / Cron Startup**:
  ```bash
  cd backend
  python -m app.workers.task_reminders --once
  python -m app.workers.task_reminders --interval-seconds 300 --upcoming-hours 24,2
  python -m app.workers.task_reminders --once --no-overdue
  ```

### Frontend Notification Experience
- **`NotificationContext`** (`frontend/src/context/NotificationContext.jsx`): Polls `/api/v1/notifications` on `VITE_NOTIFICATION_POLL_INTERVAL_MS` (`30000` default; `0` in `MODE === 'test'`), pauses while tab is hidden, cancels in-flight polling via `AbortController` on unmount, and avoids displaying alert banners in the closed topbar.
- **`NotificationBell`** (`frontend/src/components/notifications/NotificationBell.jsx`): Topbar bell button with unread badge (`data-testid="notification-unread-badge"`), recent notifications dialog, `Mark read`, `Mark all read`, `Escape` focus restoration, and workspace-synced navigation to `/tasks/:taskId`.
- **`NotificationsPage`** (`/notifications`, `frontend/src/pages/notifications/NotificationsPage.jsx`): Full Notification Center with `All` / `Unread` / `Read` tabs, `Workspace` & `Notification Type` filters, pagination, individual/bulk mark-read, deferred-auth notice banner, and `Open Task ->` navigation.

### Phase 9 Verified Regression Totals
- **PostgreSQL 16 Migration**: `0011_notifications` applied on `analytics_platform`; offline DDL verified via `alembic upgrade 0010_task_optimistic_locking:0011_notifications --sql` (exit `0`).
- **Backend Verification**: `pytest -q` (`163` passing tests, `[100%]`, exit `0`; 1 Starlette `httpx` deprecation warning), `ruff check .` (`All checks passed!`), `ruff format --check .` (`199 files already formatted`).
- **Frontend Verification**: `npx eslint src --max-warnings 0` (exit `0`), `npx vitest run --no-file-parallelism` (`15 passed (15)` test files, `69 passed (69)` tests), `npm run build` (`191 modules transformed`, exit `0`).
- **Live Playwright Browser E2E (`npx playwright test`)**: `6 passed (2.1m)` against FastAPI + PostgreSQL 16 covering Employee Directory, Admin assignment/reassignment, full task lifecycle + `409` optimistic locking + self-review `403`, cross-workspace isolation, Desktop/Tablet/Mobile responsiveness (including `/notifications`), and Notification Bell + Notification Center + UTC reminder cycle (`E2E_CLEANUP_VERIFIED_IDENTICAL_BASELINE`).

### Deferred Authentication Limitation
- Multi-employee authentication (JWT, login, registration, password hashing, refresh tokens) remains deferred. In development, all browser notification requests operate under the fixed `DEV_IDENTITY_EMAIL` identity; multi-recipient notification delivery, cross-workspace isolation, and actor exclusion are verified through unit/integration tests and controlled PostgreSQL reminder/rework helpers. External email/SMS/push delivery is out of scope.

---

## 11. Platform Monitoring, Background Worker Reliability & Operational Diagnostics (Task Phase 10)

### Implemented Safeguards
- **Operational Diagnostics**: Added `GET /api/v1/health/diagnostics` (and additive `diagnostics` on `GET /api/v1/health`) backed by `RuntimeStatusRegistry` ([app/core/runtime_status.py](app/core/runtime_status.py)) and [app/services/health_service.py](app/services/health_service.py), reporting `healthy` / `degraded` / `unavailable` separately for `api`, `database`, `migrations`, `schema`, `storage`, `background_workers`, `exports`, `task_reminder_worker`, and `notifications` without exposing credentials, `DATABASE_URL`, OS paths, or PII.
- **Structured Logging & DB Safety**: Expanded secret/PII redaction in [app/core/logging.py](app/core/logging.py), console extra-context formatting, route-template/resource-ID/error-code/exception-class access logging in [app/core/middleware.py](app/core/middleware.py), and sanitized `503 DATABASE_UNAVAILABLE` / `500 DATABASE_ERROR` handlers in [app/core/exceptions.py](app/core/exceptions.py).
- **Worker Reliability**: Added atomic export job claiming (`ExportRepository.claim_pending_job`: `PENDING -> PROCESSING`), startup stale-job recovery (`EXPORT_STALE_JOB_MINUTES`, default `30`), in-process reminder overlap lock (`_cycle_lock`), explicit rollback cleanup, single transient retry on `OperationalError`, and heartbeat/failure tracking. `TASK_REMINDER_ENABLED` remains `false` by default; no message broker was introduced.
- **Frontend Operational Console**: Upgraded `HomePage` (`frontend/src/pages/HomePage.jsx`) with all 9 subsystem cards, degraded-state recovery banner, and bounded in-memory sanitized client error ring buffer (`frontend/src/utils/errorDiagnostics.js`).

### Verified Checks (Task Phase 10)
- **Backend Ruff**: `ruff check .` (`All checks passed!`), `ruff format --check .` (`201 files already formatted`).
- **Backend Pytest**: Full suite run `task-5255` collected `173` tests (`171` passed; `2` failed: `test_structured_logging_and_redaction` inherited `LOG_LEVEL=WARNING` from fixture and `test_end_to_end_benchmark_and_source_artifact_immutability` hit `17.19s` PDF latency under concurrent frontend build load). After setting `LOG_LEVEL="INFO"` in `test_structured_logging_and_redaction`, re-running both test files (`task-5290`) passed **`14 passed, 0 failed`** (`[100%]`, exit `0`).
- **Frontend**: `npx eslint src --max-warnings 0` (exit `0`), `npx vitest run --no-file-parallelism` (**`15 passed (15)`** files, **`70 passed (70)`** tests), `npm run build` (**`192 modules transformed`**, exit `0`).
- **Isolated DB Backup/Restore & GitHub Push**: Isolated `pg_dump`/`pg_restore` verification script was not run after permission was declined alongside the instruction to hold off on pushing to GitHub. No commits have been pushed; `origin/main` remains at `400fe98`.
