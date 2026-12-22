# API Documentation (Phases 1–9)

All endpoints are versioned under `/api/v1` (except infrastructure liveness/readiness probes `/health` and `/health/ready`).

---

## 1. Global HTTP Conventions

### Request Correlation (`X-Request-ID`)
- Clients may supply `X-Request-ID` matching `^[A-Za-z0-9._-]{1,64}$`.
- Invalid or absent headers are replaced with a server-generated UUID v4.
- Every response echoes `X-Request-ID` and includes it in structured logs and error bodies.

### Security Headers
Every API response includes:
- `X-Content-Type-Options: nosniff`
- `X-Frame-Options: DENY`
- `Referrer-Policy: strict-origin-when-cross-origin`
- `Permissions-Policy: geolocation=(), microphone=(), camera=()`
- `Cache-Control: no-store` and `Pragma: no-cache` on `/api/` responses, export downloads, and shared dashboard responses (prevents proxy/browser caching of tenant data or capability tokens)

### Request Size & Pagination Bounds
- Non-multipart mutation requests (`POST`, `PUT`, `PATCH`) enforce `API_MAX_JSON_BODY_BYTES` (default `2 MiB`), returning `413 PAYLOAD_TOO_LARGE` when `Content-Length` or streamed request body size exceeds the cap.
- Multipart CSV uploads stream directly in bounded chunks up to `CSV_MAX_FILE_SIZE_BYTES`.
- All paginated endpoints bound `limit` (`<= 100`) and `offset` (`0..1_000_000`), preventing 64-bit SQL `OFFSET` overflows (`422 VALIDATION_ERROR`).

### Standardized Error Envelope
All error responses (`401`, `403`, `404`, `409`, `422`, `500`, `503`) return:

```json
{
  "error": {
    "code": "FORBIDDEN",
    "message": "Project role 'VIEWER' does not permit 'project:settings:manage'.",
    "details": {
      "permission": "project:settings:manage",
      "workspace_id": "...",
      "project_id": "..."
    },
    "request_id": "req-123"
  }
}
```

| HTTP Status | Error Codes | Meaning |
|---|---|---|
| `401` | `AUTHENTICATION_REQUIRED`, `UNAUTHORIZED` | Development identity disabled or authentication missing |
| `403` | `FORBIDDEN` | Inactive user/membership, suspended workspace, non-member access, or missing role permission |
| `404` | `NOT_FOUND` | Workspace, project, or membership missing (or project-workspace mismatch) |
| `409` | `CONFLICT` | Duplicate slug/email/membership, archived project edit, or final owner/admin protection |
| `422` | `VALIDATION_ERROR` | Schema or domain input validation failure |
| `500` | `CONFIGURATION_ERROR`, `INTERNAL_SERVER_ERROR` | Invalid server configuration or unexpected internal error |
| `503` | `SERVICE_UNAVAILABLE` | Backing dependency probe unhealthy (`/health/ready`) |

---

## 2. Development Identity Configuration & Future Auth Integration

Authentication (login, registration, Argon2 password hashing, JWTs, refresh token rotation) is deferred to the dedicated final backend stage. While deferred, Workspace and Project endpoints resolve the current caller via `get_current_actor` (`app/api/deps.py` -> `app/core/identity.py`):

- **Configuration Variables**:
  - `DEV_IDENTITY_ENABLED` (`bool`, default `false`): Must be `true` only in `APP_ENV=development` or `test`. Pydantic `Settings` and `resolve_development_actor` explicitly forbid enabling it in `staging` or `production`.
  - `DEV_IDENTITY_EMAIL` (default `dev.owner@local.analytics.internal`): Normalized fixed identity email.
  - `DEV_IDENTITY_FULL_NAME` (default `Development Workspace Owner`): Display name used when provisioning the local dev identity record.
- **Security Guarantees**:
  - Client headers (`X-User-ID`, `X-Actor-Email`, etc.) and payload fields (`owner_id`, `created_by`) are **never** trusted as proof of identity.
  - Production/staging requests or requests with `DEV_IDENTITY_ENABLED=false` receive `401 AUTHENTICATION_REQUIRED`.
- **Future JWT Integration Point**:
  - `get_current_actor` returns an `ActorIdentity(user_id, email, full_name, status, auth_mode)`. Replacing `resolve_development_actor` with JWT token verification inside `get_current_actor` activates full authentication across all services and routes without changing authorization policies or domain services.

---

## 3. Role Definitions & Permission Matrix

### Workspace Roles
- **`OWNER`**: Full workspace administration (`VIEW_WORKSPACE`, `MANAGE_WORKSPACE`, `VIEW_WORKSPACE_MEMBERS`, `MANAGE_WORKSPACE_MEMBERS`, `CREATE_PROJECT`, `LIST_ALL_WORKSPACE_PROJECTS`) and workspace-wide administrative authority across all projects in that workspace.
- **`MEMBER`**: Can view active workspace metadata (`VIEW_WORKSPACE`) and workspace member directory (`VIEW_WORKSPACE_MEMBERS`), and access **only** projects where explicitly assigned an active `ProjectMembership`.

### Project Roles & Permission Matrix

| Permission | `ADMIN` | `EDITOR` | `VIEWER` |
|---|:---:|:---:|:---:|
| `project:view` (View project & members) | Yes | Yes | Yes |
| `project:settings:manage` (Update/archive/restore project) | Yes | No | No |
| `project:members:manage` (Assign/update/remove project members) | Yes | No | No |
| `dataset:upload` (Phase 3 Upload & Preview, Phase 4 Trigger Profile) | Yes | Yes | No |
| `dataset:clean` (Phase 4 Cleaning Preview & Apply) | Yes | Yes | No |
| `dataset:versions:manage` (Phase 3 Version Metadata, Phase 8 Lifecycle) | Yes | Yes | No |
| `dashboard:edit` (Phase 5 Execute Analyses, Phase 6 Draft & Widget Authoring) | Yes | Yes | No |
| `dashboard:publish` (Phase 6 Publish Dashboards to Immutable Revisions) | Yes | No | No |
| `dashboard:view_published` (Phase 6 View Published Dashboards & Widget Data) | Yes | Yes | Yes |
| `analytics:filter` (Phase 5–6 Apply Validated Runtime Filters) | Yes | Yes | Yes |
| `dataset:inspect` (Inspect profiles, quality, completed cleaning runs & analyses) | Yes | Yes | Yes |
| `report:export` (Export permitted reports, Future Phase 9) | Yes | Yes | Yes |

*(Note: Archived projects allow read/inspect/restore permissions only; operational mutations such as membership changes require restoring the project to `active`.)*

---

## 4. Health & System Endpoints (Phase 1)

- `GET /api/v1/health`: Reports `application`, `database`, and `storage` health separately.
- `GET /health`: Lightweight liveness probe (`200 OK`).
- `GET /health/ready`: Readiness probe (`200 OK` ready, `503 Service Unavailable` degraded).
- `GET /api/v1/system/info`: Non-sensitive platform metadata, hierarchy, capabilities, and 12-phase roadmap.
- `GET /docs`, `GET /redoc`, `GET /api/v1/openapi.json`: OpenAPI documentation.

---

## 5. Workspace Management APIs (Phase 2)

### `POST /api/v1/workspaces` (`201 Created`)
Create a new workspace and assign the creating actor as initial active `OWNER`.
- **Body**: `{ "name": "Acme Corp", "slug": "acme-corp" (optional), "description": "..." (optional) }`
- **Errors**: `409` duplicate slug, `422` validation error.

### `GET /api/v1/workspaces` (`200 OK`)
List workspaces where the active actor holds an active `WorkspaceMembership`.
- **Query Params**: `status` (`active` | `suspended`), `search`, `sort_by` (`created_at` | `name`), `sort_order` (`asc` | `desc`), `limit` (1–100), `offset` (>=0).
- **Response**: `{ "items": [WorkspaceResponse], "meta": { "total", "limit", "offset" } }`.

### `GET /api/v1/workspaces/{workspace_id}` (`200 OK`)
Retrieve a workspace (requires active `WorkspaceMembership`).

### `PATCH /api/v1/workspaces/{workspace_id}` (`200 OK`)
Update workspace `name`, `description`, or `status` (`active` | `suspended`). Requires `WorkspaceRole.OWNER`. (Slug is immutable.)

### `GET /api/v1/workspaces/{workspace_id}/members` (`200 OK`)
List workspace memberships joined with user identity info.
- **Query Params**: `workspace_role` (`OWNER` | `MEMBER`), `status` (`active` | `suspended`), `limit`, `offset`.

### `POST /api/v1/workspaces/{workspace_id}/members` (`201 Created`)
Assign an existing user identity (by normalized email) or provision a new non-auth user identity into the workspace. Requires `WorkspaceRole.OWNER`.
- **Body**: `{ "email": "analyst@example.com", "full_name": "Analyst User" (required for new user), "workspace_role": "MEMBER" | "OWNER" }`
- **Errors**: `409` duplicate membership, `422` missing `full_name` for new user or inactive user.

### `PATCH /api/v1/workspaces/{workspace_id}/members/{user_id}` (`200 OK`)
Update `workspace_role` or membership `status`. Requires `WorkspaceRole.OWNER`.
- **Protection**: Rejects (`409`) demoting or suspending the final active workspace `OWNER`.

### `DELETE /api/v1/workspaces/{workspace_id}/members/{user_id}` (`204 No Content`)
Remove a member from the workspace. Requires `WorkspaceRole.OWNER`.
- **Protections**:
  - Rejects (`409`) removing the final active workspace `OWNER`.
  - Rejects (`409`) removing a member who is the sole active `ADMIN` of any active project in that workspace.
  - Atomically cleans up the user's non-blocking project memberships in that workspace.

---

## 6. Project Management APIs (Phase 2)

### `POST /api/v1/workspaces/{workspace_id}/projects` (`201 Created`)
Create a project within `workspace_id` and assign the creator as initial `ProjectRole.ADMIN`. Requires `WorkspaceRole.OWNER`.
- **Body**: `{ "name": "Cohort Analysis", "slug": "cohort-analysis" (optional), "description": "..." (optional) }`
- **Errors**: `409` duplicate slug within workspace.

### `GET /api/v1/workspaces/{workspace_id}/projects` (`200 OK`)
List accessible projects in `workspace_id`. Workspace `OWNER` sees all workspace projects; Workspace `MEMBER` sees only projects where they hold an active `ProjectMembership`.
- **Query Params**: `status` (`active` | `archived`), `search`, `sort_by` (`created_at` | `name` | `updated_at`), `sort_order` (`asc` | `desc`), `limit`, `offset`.

### `GET /api/v1/projects/{project_id}` (`200 OK`)
Retrieve project details. Optional `workspace_id` query param enforces explicit workspace-project matching (`404` on mismatch).

### `PATCH /api/v1/projects/{project_id}` (`200 OK`)
Update `name`, `description`, or `status` (`active` | `archived`). Requires `ProjectRole.ADMIN` or `WorkspaceRole.OWNER`. Metadata edits on archived projects require restoring `status: "active"`.

### `DELETE /api/v1/projects/{project_id}` (`200 OK`)
Soft-archive a project (`status: "archived"`) while preserving future dataset and dashboard history. Requires `ProjectRole.ADMIN` or `WorkspaceRole.OWNER`. Returns `409` if already archived.

---

## 7. Project Membership APIs (Phase 2)

### `GET /api/v1/projects/{project_id}/members` (`200 OK`)
List project members. Requires `ProjectPermission.VIEW_PROJECT`.
- **Query Params**: `workspace_id` (optional), `role` (`ADMIN` | `EDITOR` | `VIEWER`), `status` (`active` | `suspended`), `limit`, `offset`.

### `POST /api/v1/projects/{project_id}/members` (`201 Created`)
Assign an active member of the project's workspace to the project. Requires `ProjectPermission.MANAGE_PROJECT_MEMBERSHIPS` (`ADMIN` or `OWNER`).
- **Body**: `{ "user_id": "<uuid>", "role": "ADMIN" | "EDITOR" | "VIEWER" }`
- **Protections**: Rejects workspace outsiders (`403`), duplicate assignments (`409`), inactive users (`422`), and archived projects (`409`).

### `PATCH /api/v1/projects/{project_id}/members/{user_id}` (`200 OK`)
Change a project member's `role` or `status`. Requires `MANAGE_PROJECT_MEMBERSHIPS`.
- **Protection**: Rejects (`409`) demoting or suspending the final active project `ADMIN`.

### `DELETE /api/v1/projects/{project_id}/members/{user_id}` (`204 No Content`)
Remove a member from a project. Requires `MANAGE_PROJECT_MEMBERSHIPS`.
- **Protection**: Rejects (`409`) removing the final active project `ADMIN`.

---

## 8. Universal CSV Ingestion & Dataset APIs (Phase 3)

*(All dataset routes enforce workspace + project isolation via `resolve_project_access` and never expose internal storage keys or local filesystem paths. `ADMIN` and `EDITOR` may preview/upload; `VIEWER` receives `403` on preview/upload and may inspect permitted dataset metadata, versions, and jobs.)*

### `POST /api/v1/projects/{project_id}/datasets/preview` (`200 OK`)
Inspect an uploaded CSV temporarily without persisting database records or storage objects.
- **Multipart Form**: `file` (`.csv`), optional `encoding`, `delimiter` (`,`, `;`, `\t`, `|`), `has_header` (`true` | `false`).
- **Response**: `{ "filename", "detected_encoding", "detected_delimiter", "has_header", "column_count", "row_count_sampled", "sample_rows", "schema", "warnings", "errors", "can_import" }`.
- **Errors**: `403` (Viewer/unauthorized), `413` (`PAYLOAD_TOO_LARGE`), `422` (non-CSV extension, binary/spoofed magic bytes, empty file, invalid encoding).

### `POST /api/v1/projects/{project_id}/datasets/upload` (`201 Created`)
Stream, validate, infer schema, convert to ZSTD Parquet, and persist immutable original CSV + version metadata.
- **Multipart Form**: `file` (`.csv`), `name` (required for new dataset), optional `description`, optional `dataset_id` (upload new version to existing active dataset), optional `encoding`, `delimiter`, `has_header`.
- **Response**: `{ "dataset": DatasetResponse, "version": DatasetVersionResponse, "job": DatasetProcessingJobResponse }`.
- **Failure & Retry Behavior**:
  - Validation or conversion failures persist a `FAILED` `DatasetProcessingJob` (traceable via `GET /api/v1/dataset-jobs/{job_id}`) and return `422` with `job_id`, leaving previous completed versions intact and cleaning temporary artifacts.
  - Duplicate SHA-256 checksum uploads against the same `dataset_id` return `409 Conflict`.

### `GET /api/v1/projects/{project_id}/datasets` (`200 OK`)
List datasets in a project with pagination (`limit`, `offset`), status filter (`active` | `archived`), `search`, and sorting (`created_at`, `name`, `updated_at`).

### `GET /api/v1/datasets/{dataset_id}` (`200 OK`)
Retrieve logical dataset metadata (`INSPECT_DATA`).

### `GET /api/v1/datasets/{dataset_id}/versions` (`200 OK`)
List versions (newest first) with checksums, encoding/delimiter metadata, row/column counts, and inferred `schema_metadata` (never exposing storage keys).

### `GET /api/v1/datasets/{dataset_id}/versions/{version_id}` (`200 OK`)
Retrieve a specific dataset version's metadata and schema.

### `GET /api/v1/datasets/{dataset_id}/jobs` (`200 OK`)
List processing jobs (`PENDING`, `UPLOADING`, `PROCESSING`, `COMPLETED`, `FAILED`, `CANCELLED`) for a dataset, filterable by `status`.

#### `GET /api/v1/dataset-jobs/{job_id}` (`200 OK`)
Retrieve processing job status and safe error telemetry (`error_code`, `error_message`), scoped strictly to the owning project.

---

## 9. Data Profiling, Quality Validation & Non-Destructive Cleaning APIs (Phase 4)

*(All Phase 4 routes enforce strict workspace, project, dataset, and dataset-version lineage. Physical storage keys (`analytical_storage_key`, `output_storage_key`) and local paths are never returned. Synchronous execution uses bounded-memory DuckDB queries.)*

### Role Access Rules
- **`ADMIN` & `EDITOR`**: Can trigger profiling (`POST /profile`), inspect profiles/quality, preview cleaning (`POST /cleaning/preview`), apply cleaning (`POST /cleaning/apply`), and inspect all cleaning runs.
- **`VIEWER`**: Can inspect completed profiles (`GET /profile`), quality reports (`GET /quality`, `GET /quality/{issue_code}`), column profiles (`GET /columns/{column_name}/profile`), and **completed** cleaning runs/summaries/rows (`403` on non-completed runs and on `POST /profile`, `POST /cleaning/preview`, and `POST /cleaning/apply`).

### Profiling & Quality Endpoints

#### `POST /api/v1/datasets/{dataset_id}/versions/{version_id}/profile` (`200 OK`)
Compute (or retrieve cached) synchronous profile and data quality report from the version's analytical Parquet.
- **Query Params**: `force` (`bool`, default `false` — recomputes and updates the existing `DatasetProfile` row in-place without duplicating profile records).
- **Execution & Idempotency**: One `DatasetProfile` per `dataset_version_id`. Rejects incomplete dataset versions (`409`).
- **Metrics Computed**:
  - Dataset-level: `total_rows`, `total_columns`, `missing_cells`, `missing_percentage`, `empty_rows`, `duplicate_rows` (excess rows `total_rows - distinct_rows`), `duplicate_row_groups`, `distinct_rows`, `dataset_size_bytes`, `analytical_size_bytes`, `column_type_counts`, `columns_with_issues`, `issue_count`.
  - Column-level: `non_null_count`, `null_count`, `missing_percentage`, `distinct_count`, `unique_percentage`, `duplicate_value_count`, string metrics (`min_length`, `max_length`, `avg_length`, `empty_string_count`, `whitespace_only_count`, `leading_trailing_whitespace_count`, `null_like_token_count`, `long_text_count`), numeric metrics for non-identifier numeric columns (`min`, `max`, `mean`, `median`, `stddev`, `sum`, `q25`, `q75`, `p05`, `p95`, `iqr`, `zero_count`, `negative_count`, `non_finite_count`, `outlier_count`), boolean counts (`true_count`, `false_count`), capped `top_values` (up to 10), and low-cardinality `frequency_distribution` (distinct count <= 25). Leading-zero / structural identifier columns skip meaningless averages, sums, and outlier flags.

#### `GET /api/v1/datasets/{dataset_id}/versions/{version_id}/profile` (`200 OK`)
Retrieve the latest completed profile (`404` if not yet profiled).

#### `GET /api/v1/datasets/{dataset_id}/versions/{version_id}/quality` (`200 OK`)
Retrieve paginated quality summary and ordered issues.
- **Query Params**: `severity` (`INFO` | `LOW` | `MEDIUM` | `HIGH` | `CRITICAL`), `category`, `column_name`, `limit` (`1–200`, default `50`), `offset` (`>=0`).

#### `GET /api/v1/datasets/{dataset_id}/versions/{version_id}/quality/{issue_code}` (`200 OK`)
Filter issues matching a stable `issue_code` (`PaginatedResponse` with `items` and `meta`).

#### `GET /api/v1/datasets/{dataset_id}/versions/{version_id}/columns/{column_name}/profile` (`200 OK`)
Retrieve detailed statistics for a single column (`404` if column not found).

#### Quality Issue Codes & Severity Rules
| Issue Code | Category | Severity Rules |
|---|---|---|
| `EMPTY_DATASET` | `structure` | `CRITICAL` (`total_rows == 0`) |
| `EMPTY_ROWS` | `completeness` | `MEDIUM` (>= 5%), `LOW` (< 5%) |
| `DUPLICATE_ROWS` | `uniqueness` | `HIGH` (>= 20%), `MEDIUM` (>= 5%), `LOW` (< 5%) |
| `EMPTY_COLUMN` | `completeness` | `MEDIUM` (100% null/empty/whitespace) |
| `MISSING_VALUES` | `completeness` | `HIGH` (>= 50%), `MEDIUM` (>= 10%), `LOW` (< 10%) |
| `CONSTANT_COLUMN` | `structure` | `INFO` (1 distinct non-null value across > 1 row) |
| `EMPTY_STRINGS` | `formatting` | `MEDIUM` (>= 10%), `LOW` (< 10%) |
| `WHITESPACE_VALUES` | `formatting` | `MEDIUM` (>= 10%), `LOW` (< 10%) |
| `LEADING_TRAILING_WHITESPACE` | `formatting` | `LOW` |
| `DUPLICATE_VALUES` | `uniqueness` | `HIGH` (>= 20%), `MEDIUM` (< 20%) — identifier-like columns only |
| `INVALID_NUMERIC_VALUES` | `validity` | `HIGH` (>= 10%), `MEDIUM` (< 10%) |
| `INVALID_DATE_VALUES` | `validity` | `HIGH` (>= 10%), `MEDIUM` (< 10%) |
| `INVALID_BOOLEAN_VALUES` | `validity` | `MEDIUM` |
| `TYPE_INCONSISTENCY` | `consistency` | `HIGH` (>= 10%), `MEDIUM` (< 10%) |
| `UNUSUALLY_LONG_TEXT` | `structure` | `LOW` (>= 5%), `INFO` (< 5%) for length > 500 chars |
| `POTENTIALLY_MALFORMED_EMAIL` | `validity` | `LOW` (optional name-hinted generic pattern check) |
| `POTENTIALLY_MALFORMED_URL` | `validity` | `LOW` (optional name-hinted generic pattern check) |
| `NUMERIC_OUTLIERS` | `outliers` | `MEDIUM` (>= 5%), `LOW` (< 5%) via `1.5 * IQR` fences |

*(Issue examples are strictly capped at `<= 5` truncated values.)*

### Cleaning Configuration, Preview & Execution Endpoints

Supported deterministic operations (executed in caller-supplied sequence; `operations` length `1–50`):
- **Text**: `trim_whitespace`, `normalize_whitespace`, `empty_to_null`, `normalize_null_tokens` (`tokens`, `case_sensitive`), `normalize_case` (`case_mode`: `lower` | `upper` | `title`).
- **Duplicates & Empty Data**: `remove_duplicates` (`subset_columns`, `keep`: `first` | `last`), `remove_empty_rows`, `drop_empty_columns` (rejects non-empty columns unless 100% null/whitespace).
- **Type Conversion**: `cast_column_type` (`column`, `target_type`: `INTEGER` | `DECIMAL` | `BOOLEAN` | `DATE` | `DATETIME` | `TEXT`, `mode`: `safe` | `strict`, optional `date_format`). In `safe` mode unconvertible values are preserved or converted without silently discarding failures; in `strict` mode conversion failures abort apply (`422`, run marked `FAILED`).
- **Outliers**: `handle_outliers` (`column`, `method`: `iqr`, `action`: `flag` | `clip` | `remove`, `iqr_multiplier`, optional `flag_column_name`).

> **Data Immutability & Reversibility**:
> Destructive-to-derived-output operations (`remove_duplicates`, `remove_empty_rows`, `drop_empty_columns`, `handle_outliers` `clip`/`remove`, value rewriting, strict casts) modify **only** the new derived `cleaned.parquet` artifact generated by `/cleaning/apply`. Because `raw.csv` and the source version's `data.parquet` remain bit-for-bit immutable, any applied cleaning run is completely reversible by running a new cleaning pipeline against `source_version_id`.

#### `POST /api/v1/datasets/{dataset_id}/versions/{version_id}/cleaning/preview` (`200 OK`)
Execute cleaning steps against a temporary DuckDB workspace without persisting output files or `DatasetCleaningRun` records.
- **Example Request**:
```json
{
  "operations": [
    { "op": "remove_empty_rows" },
    { "op": "trim_whitespace", "columns": ["department", "notes"] },
    { "op": "empty_to_null", "columns": ["notes"] },
    { "op": "remove_duplicates", "keep": "first" },
    { "op": "handle_outliers", "column": "score", "action": "flag" }
  ]
}
```
- **Response**: `{ "dataset_id", "source_version_id", "summary": { "before_rows", "after_rows", "before_columns", "after_columns", "rows_removed", "columns_removed", "columns_added", "cells_modified", "nulls_added", "nulls_removed", "duplicates_removed", "conversion_failures", "operations", "warnings", "errors", "safe_to_apply" }, "output_schema", "sample_rows" }`.

#### `POST /api/v1/datasets/{dataset_id}/versions/{version_id}/cleaning/apply` (`201 Created`)
Validate configuration, persist a `DatasetCleaningRun` (`PENDING` -> `PROCESSING` -> `COMPLETED` / `FAILED`), write `cleaned.parquet` atomically via `StorageBackend`, and compute `output_checksum_sha256`.
- Supports optional `idempotency_key` (`409` if reused with a different config; idempotent replay returns existing completed run).
- Rejects concurrent identical configurations on the same `source_version_id` (`409 CONCURRENT_CLEANING_RUN`).
- On execution error, cleans up partial artifacts from storage, records `FAILED` status with sanitized error telemetry, and leaves source artifacts untouched.

#### `GET /api/v1/datasets/{dataset_id}/cleaning-runs` (`200 OK`)
List cleaning runs for a dataset (filterable by `source_version_id`, `status`; paginated `limit`, `offset`).

#### `GET /api/v1/datasets/{dataset_id}/cleaning-runs/{run_id}` (`200 OK`)
Retrieve full run metadata and lineage (`source_version_id`, `output_row_count`, `output_column_count`, `output_checksum_sha256`, `cleaning_summary`).

#### `GET /api/v1/datasets/{dataset_id}/cleaning-runs/{run_id}/summary` (`200 OK`)
Retrieve only `CleaningSummaryResponse` for a run.

#### `GET /api/v1/datasets/{dataset_id}/cleaning-runs/{run_id}/rows` (`200 OK`)
Server-controlled paginated inspection (`limit` `1–100`, `offset` `>=0`) of rows from a `COMPLETED` run's `cleaned.parquet` without exposing storage keys or filesystem paths.

---

## 10. Universal Automatic Analytics & Intelligence Engine APIs (Phase 5)

*(All Phase 5 routes execute synchronously in bounded DuckDB memory capped at `ANALYTICS_QUERY_TIMEOUT_SECONDS` (default 15s), enforce workspace/project/dataset/version/cleaning-run lineage, and never expose `result_storage_key` or filesystem paths. Schemas live in `app/schemas/analytics.py` to match sibling Phase 1–4 naming conventions.)*

### Role Access & Source Selection Rules
- **`ADMIN` & `EDITOR`**: Allowed to initiate and persist analyses (`POST .../analytics/*`) and inspect all saved analysis history and results.
- **`VIEWER`**: Allowed to inspect overview (`GET .../analytics`), history (`GET .../history`), and completed analysis metadata/results (`GET .../{analysis_id}`, `/{analysis_id}/result`); receives `403` on all `POST` endpoints and on non-completed analyses.
- **Explicit Source Selection**: Every `POST` request accepts an optional `cleaning_run_id` UUID (and `GET .../analytics` accepts `?cleaning_run_id=`), plus `save_result` (`bool`, default `true`), `analysis_name`, and `idempotency_key`:
  - When `cleaning_run_id` is omitted, the engine reads `DatasetVersion.analytical_storage_key` (`source_kind="dataset_version"`).
  - When `cleaning_run_id` is provided, it must belong to the same dataset and `version_id` and have status `COMPLETED`; `FAILED`/`PENDING`/`PROCESSING` cleaning runs return `409 Conflict`.
  - Persisted runs store `source_checksum_sha256` (matching `data.parquet` or `cleaned.parquet`), `config_hash`, `engine_name`, and `engine_version` inside `DatasetAnalysis` (`PENDING -> PROCESSING -> COMPLETED / FAILED`). Payloads `<= ANALYTICS_INLINE_RESULT_MAX_BYTES` (256 KB) store in `result_payload`; larger results offload transparently to `StorageBackend` (`result.json`).

### Allowed Aggregation Functions & Compatibility
`COUNT`, `COUNT_DISTINCT`, `SUM`, `AVG`, `MIN`, `MAX`, `MEDIAN`, `STDDEV`, `VARIANCE`.
- `COUNT` (optional column) and `COUNT_DISTINCT` support all column types.
- `MIN` and `MAX` support numeric, temporal, boolean, and text columns.
- `SUM`, `AVG`, `MEDIAN`, `STDDEV`, and `VARIANCE` require numeric columns and reject `TEXT`, `DATE`/`DATETIME`, `BOOLEAN`, and identifier-like columns (`422`). Arbitrary client SQL expressions are strictly rejected.

### Filter AST Specification
Filters accept a recursive `FilterGroup` (`logic`: `"AND" | "OR"`, max nesting depth `3`, max leaf rules `25`) using 14 allowlisted operators compiled strictly via parameterized `?` bindings and `quote_ident`:
- `equals`, `not_equals`, `greater_than`, `greater_than_or_equal`, `less_than`, `less_than_or_equal`, `between` (inclusive 2-element `[low, high]`), `in`, `not_in` (max `100` items), `contains`, `starts_with`, `ends_with` (`case_sensitive` bool, text columns only, max length `500`), `is_null`, `is_not_null`.

### Trend, Correlation, Outlier & Automatic Recommendation Rules
- **Trend Granularities & Timezones**: Supports `day`, `week` (ISO Monday start), `month`, `quarter`, and `year`. Stored `DATE` values act as calendar dates and `DATETIME` values operate consistently under `"naive_utc"` semantics without local OS timezone shifting. `missing_periods` defaults to `"omit"` (`"null"` / `"zero"` fill a bounded spine capped at 1,000 periods). Invalid non-null date strings are counted (`invalid_date_count`) and reported in `warnings`.
- **Correlation**: Supports `"pearson"`, `"spearman"` (tie-aware rank correlation), or `"both"` across up to 12 non-identifier numeric columns (`min_sample_size` default `5`), reporting sample counts, constant-column warnings, and an explicit non-causation disclaimer.
- **Distributions & Outliers**: Deterministic equal-width numeric histograms (`2–50` bins) for non-identifier measures (or top-N categorical breakdown for text/identifier columns), plus IQR (`1.5 * multiplier`) and Z-score (`|z| > threshold`) anomaly detection accompanied by an explicit non-error/non-fraud note.
- **Relationship Discovery & Auto Analysis**: Classifies columns into `numeric_measures`, `categorical_dimensions`, `temporal_dimensions`, `boolean_columns`, `identifier_columns`, `high_cardinality_text`, and `low_signal_columns`, computing Pearson/Spearman correlations, ANOVA categorical-numeric variance explained ($\eta^2 = SSB / SST$), temporal coverage spans, and shared co-missingness Jaccard overlap to propose schema-validated recommendations without domain hardcoding.

### Version-Scoped Analytical Endpoints

- **`GET /api/v1/datasets/{dataset_id}/versions/{version_id}/analytics` (`200 OK`)**: Column classifications, `available_analysis_types`, and recent saved analyses (supports `?cleaning_run_id=`).
- **`POST /api/v1/datasets/{dataset_id}/versions/{version_id}/analytics/auto` (`200 OK`)**: Classify schema, incorporate Phase 4 `DatasetProfile` quality context if present, run bounded starter summaries, and emit up to `max_recommendations` (`1–20`) validated configs.
- **`POST /api/v1/datasets/{dataset_id}/versions/{version_id}/analytics/numeric` (`200 OK`)**: Summary metrics (`sum`, `min`, `max`, `mean`, `median`, `stddev`, `variance`, `q25`, `q75`, `p05`/`p10`/`p90`/`p95`, `iqr`, zeros, negatives, non-finite & outlier counts; excludes identifier columns unless `allow_identifier_metrics=true`).
- **`POST /api/v1/datasets/{dataset_id}/versions/{version_id}/analytics/categorical` (`200 OK`)**: Top-N frequencies (`top_n` `1–50`), percentages, remaining counts, SQL `NULL` vs `""` counts, and rare-category stats.
- **`POST /api/v1/datasets/{dataset_id}/versions/{version_id}/analytics/aggregate` (`200 OK`)**: Multi-column `group_by` (`1–5`), multi-metric projections (`1–10`), validated `filters`, `sort_by`/`sort_order`, `limit`/`offset` (`<= 500`), and group percentages.

```json
// Example POST .../analytics/aggregate Request
{
  "group_by": ["category", "region"],
  "metrics": [
    { "function": "COUNT", "alias": "record_count" },
    { "column": "amount", "function": "SUM", "alias": "total_amount" },
    { "column": "amount", "function": "AVG", "alias": "avg_amount" }
  ],
  "filters": {
    "logic": "AND",
    "conditions": [
      { "column": "amount", "operator": "between", "values": [10.0, 500.0] },
      { "column": "category", "operator": "is_not_null" }
    ]
  },
  "sort_by": "total_amount",
  "sort_order": "desc",
  "limit": 20
}
```

```json
// Example POST .../analytics/aggregate Response (abbreviated)
{
  "analysis": { "id": "...", "analysis_type": "grouped_aggregation", "status": "COMPLETED" },
  "persisted": true,
  "source_kind": "dataset_version",
  "source_version_id": "...",
  "source_cleaning_run_id": null,
  "source_checksum_sha256": "...",
  "result": {
    "matched_rows": 420,
    "total_groups": 8,
    "truncated": false,
    "rows": [
      { "category": "North", "region": "East", "_group_count": 120, "_group_percentage": 28.57, "total_amount": 15400.0, "avg_amount": 128.33 }
    ]
  }
}
```

- **`POST /api/v1/datasets/{dataset_id}/versions/{version_id}/analytics/trend` (`200 OK`)**: Temporal trend aggregation.

```json
// Example POST .../analytics/trend Request
{
  "date_column": "event_date",
  "granularity": "month",
  "measures": [
    { "column": "amount", "function": "SUM", "alias": "monthly_total" },
    { "function": "COUNT", "alias": "events" }
  ],
  "group_by_column": "region",
  "missing_periods": "zero"
}
```

- **`POST /api/v1/datasets/{dataset_id}/versions/{version_id}/analytics/correlation` (`200 OK`)**: Pearson/Spearman matrices & pairwise results.
- **`POST /api/v1/datasets/{dataset_id}/versions/{version_id}/analytics/distribution` (`200 OK`)**: Deterministic equal-width numeric histogram bins or categorical top-N frequencies.
- **`POST /api/v1/datasets/{dataset_id}/versions/{version_id}/analytics/outliers` (`200 OK`)**: IQR/Z-score anomaly summary with bounded examples and disclaimer.
- **`POST /api/v1/datasets/{dataset_id}/versions/{version_id}/analytics/relationships` (`200 OK`)**: Candidate numeric correlations, $\eta^2$ category-measure variance pairs, temporal series candidates, and shared missingness pairs.

### Dataset Analysis History & Results Endpoints

- **`GET /api/v1/datasets/{dataset_id}/analytics/history` (`200 OK`)**: Paginated (`limit` `1–100`, `offset`) saved analyses filterable by `source_version_id`, `source_cleaning_run_id`, `analysis_type`, `status`.
- **`GET /api/v1/datasets/{dataset_id}/analytics/{analysis_id}` (`200 OK`)**: Analysis metadata and immutable source checksum lineage.
- **`GET /api/v1/datasets/{dataset_id}/analytics/{analysis_id}/result` (`200 OK`)**: Full result payload loaded transparently from inline JSON or `StorageBackend` (`409` if not `COMPLETED`).

---

## 11. Automatic Dashboard Generation & Dashboard Management APIs (Phase 6)

*(All dashboard routes enforce project-level RBAC via Phase 2 `permission_service` & `scoping_service`, composite tenant/source FKs on `Dashboard`, `DashboardWidget`, and `DashboardRevision`, and strict schema + column compatibility checks. Storage keys and filesystem paths are never returned.)*

### Dashboard Lifecycle, Revisions & Publication Isolation
- **Statuses**: `DRAFT`, `PUBLISHED`, `ARCHIVED`. Visibility is strictly scoped to active project members (no public/anonymous access).
- **Name Uniqueness Policy**: Non-archived (`status != 'ARCHIVED'`) dashboards enforce case-insensitive, whitespace-normalized uniqueness per project (`ix_dashboards_project_active_name_unique`). Archiving releases the dashboard name for reuse.
- **Optimistic Concurrency**: Mutating endpoints accept `expected_version` (`int`) matched against `Dashboard.version_number`, returning `409 OPTIMISTIC_LOCK_CONFLICT` on stale updates.
- **Published Snapshot Isolation**:
  - `POST /dashboards/{dashboard_id}/publish` (`ADMIN` only via `PUBLISH_DASHBOARD`) creates an immutable `DashboardRevision` (`is_published_snapshot=true`) and advances `published_revision_id`.
  - Subsequent edits by `ADMIN` or `EDITOR` modify only the live working draft; **`VIEWER`** requests (`GET /projects/{pid}/dashboards`, `GET /dashboards/{id}`, `GET /dashboards/{id}/widgets`, `GET /dashboards/{id}/revisions`, `GET /dashboards/{id}/widgets/{wid}/data`) strictly receive published snapshots (`403` on drafts or unpublished revisions).

### Role Permissions Matrix (Dashboards)
- **`ADMIN`**: Recommend, preview, generate, create, edit, duplicate, add/update/delete/reorder widgets, archive, publish, view drafts & published snapshots.
- **`EDITOR`**: Recommend, preview, generate, create, edit, duplicate, add/update/delete/reorder widgets, view drafts & published snapshots; **`403` on `/publish` and `/archive`**.
- **`VIEWER`**: List/inspect published dashboards, published revisions, and widget data (with allowed runtime/dashboard filters); **`403` on drafts and all mutating/generation/preview/duplicate endpoints**.

### Supported Widget Types & Chart Configurations
1. **KPI (`widget_type="kpi"`)**: Single scalar aggregate (`COUNT`, `COUNT_DISTINCT`, `SUM`, `AVG`, `MIN`, `MAX`, `MEDIAN`) + optional `comparison` (`fixed_target` or `previous_period`).
2. **Table (`widget_type="table"`)**: Selected columns (`1–25`), sorting, bounded `page_size <= 100`, pagination, filters.
3. **Bar Chart (`widget_type="chart"`, `chart_type="bar"`)**: `vertical`, `horizontal`, `grouped`, or `stacked` variants (`series_column` required for grouped/stacked).
4. **Line & Area Charts (`chart_type="line" | "area"`)**: `time_series` mode (validated temporal `date_column`, `granularity`, `missing_periods`) or `category` mode.
5. **Pie & Donut (`chart_type="pie" | "donut"`)**: Bounded `max_slices` (`2–12`), optional `"Other"` rollup; auto-recommender restricts to `<= 8` categories.
6. **Histogram (`chart_type="histogram"`)**: Numeric non-identifier equal-width distribution bins (`2–50`).
7. **Scatter (`chart_type="scatter"`)**: Distinct numeric non-identifier axes (`x_column != y_column`), optional `color_by_column`, bounded `limit <= 500`, plus `pearson_r`.
8. **Heatmap (`chart_type="heatmap"`)**: Either `correlation_matrix` (`2–12` numeric measures) or `grouped_matrix` (2 dimensions + measure, `limit <= 200`).
9. **Data Quality (`widget_type="quality"`)**: Phase 4 `DatasetProfile` severity summary & top issues (`<= 25`).
10. **Text / Insight (`widget_type="text"`)**: Curated `content` (`<= 4000` chars) with optional deterministic Phase 5 `summary_bindings` (no AI/LLM fabrication).

### Layout Grid Rules (12-Column Library-Agnostic Grid)
- Desktop grid defaults to 12 columns (`LayoutGridConfig`: `columns` `4–24`, `allow_overlap: false` default).
- Every visible widget validates non-negative coordinates, type-specific min/max widths/heights, zero overflow (`position_x + width <= columns`), and non-overlap (`422 LAYOUT_OVERLAP_CONFLICT`), and returns breakpoint hints (`lg`/`md`/`sm`).

### Dashboard-Level Filters, Runtime Filters & Source Freshness
- **`default_filters` (`DashboardFilterSpec`)**: Explicit `{ dataset_id, column }` mappings allow multi-dataset dashboards without false cross-dataset assumptions. Filters without a mapping for a widget's dataset are ignored cleanly and reported in `applied_filters.ignored_dashboard_filters`.
- **Runtime `filters` & `dashboard_filters` on `GET .../widgets/{widget_id}/data`**: Strictly restricted to `allowed_filter_columns` or mapped dashboard filter columns (`422 RUNTIME_FILTER_COLUMN_NOT_ALLOWED` otherwise), bounded by `DASHBOARD_MAX_RUNTIME_FILTERS` (15), and compiled exclusively through Phase 5 `filter_service`.
- **Freshness & Archived Datasets**: Widgets store `expected_source_checksum`. Runtime execution checks current Parquet SHA-256 (`409 SOURCE_CHECKSUM_MISMATCH` on unexpected drift). Archived datasets remain readable with `dataset_archived: true` and a warning, while creating or updating widgets against archived datasets is rejected (`409 ARCHIVED_DATASET_SOURCE`).

### Dashboard Endpoints & Examples

- **`POST /api/v1/projects/{project_id}/dashboards/recommend` (`200 OK`)**: Non-persisted automatic widget & layout recommendations (`can_generate: false` for empty/unusable datasets).
- **`POST /api/v1/projects/{project_id}/dashboards/preview` (`200 OK`)**: Full validation + layout check + widget sample execution without persistence (skips hidden widgets).
- **`POST /api/v1/projects/{project_id}/dashboards/generate` (`201 Created`)**: Creates a `DRAFT` dashboard, validated widgets, and initial revision. Rejects failed/incomplete cleaning runs (`409`) and empty datasets (`422`).
- **`POST /api/v1/projects/{project_id}/dashboards` (`201 Created`)** & **`GET /api/v1/projects/{project_id}/dashboards` (`200 OK`)**
- **`GET /api/v1/dashboards/{dashboard_id}` (`200 OK`, `?snapshot=auto|draft|published`)** & **`PATCH /api/v1/dashboards/{dashboard_id}` (`200 OK`)**
- **`POST /api/v1/dashboards/{dashboard_id}/archive` (`200 OK`)** & **`POST /api/v1/dashboards/{dashboard_id}/duplicate` (`201 Created`)**
- **`POST /api/v1/dashboards/{dashboard_id}/publish` (`200 OK`)**
- **`POST /api/v1/dashboards/{dashboard_id}/widgets` (`201 Created`)**, **`GET .../widgets`**, **`PATCH .../widgets/{widget_id}`**, **`DELETE .../widgets/{widget_id}` (`204 No Content`)**, **`POST .../widgets/reorder`**
- **`GET /api/v1/dashboards/{dashboard_id}/widgets/{widget_id}/data` (`200 OK`)**
- **`GET /api/v1/dashboards/{dashboard_id}/revisions`** & **`GET /api/v1/dashboards/{dashboard_id}/revisions/{revision_id}`**

```json
// Example POST /api/v1/projects/{project_id}/dashboards/generate Request
{
  "dataset_id": "...",
  "dataset_version_id": "...",
  "name": "Operations KPI & Trend Overview",
  "preferred_sections": ["kpis", "trends", "breakdowns", "distributions", "quality"],
  "max_widgets": 8
}
```

```json
// Example POST /api/v1/projects/{project_id}/dashboards/create Widget & Preview Body
{
  "name": "Regional Performance",
  "default_filters": [
    {
      "filter_id": "region_eq",
      "label": "Region",
      "operator": "equals",
      "mappings": [{ "dataset_id": "...", "column": "region" }],
      "allow_runtime_override": true
    }
  ],
  "widgets": [
    {
      "title": "Total Amount",
      "widget_type": "kpi",
      "position_x": 0,
      "position_y": 0,
      "width": 3,
      "height": 2,
      "data_source": {
        "dataset_id": "...",
        "dataset_version_id": "...",
        "allowed_filter_columns": ["region"]
      },
      "configuration": {
        "metric": { "column": "amount", "function": "SUM", "alias": "sum_amount" }
      }
    }
  ]
}
```

```json
// Example GET /api/v1/dashboards/{dashboard_id}/widgets/{widget_id}/data Response (abbreviated)
{
  "dashboard_id": "...",
  "widget_id": "...",
  "title": "Total Amount",
  "widget_type": "kpi",
  "chart_type": null,
  "data_schema": { "fields": [{ "name": "sum_amount", "type": "DECIMAL" }] },
  "labels": ["sum_amount"],
  "series": [{ "name": "sum_amount", "data": [2100.0] }],
  "values": [2100.0],
  "rows": [],
  "source_info": {
    "dataset_id": "...",
    "dataset_version_id": "...",
    "source_kind": "dataset_version",
    "source_checksum_sha256": "...",
    "dataset_archived": false
  },
  "applied_filters": {
    "dashboard_filters_applied": [{ "filter_id": "region_eq", "column": "region", "operator": "equals" }],
    "ignored_dashboard_filters": [],
    "runtime_filters_active": false
  },
  "warnings": [],
  "execution_metadata": { "cached": false, "duration_ms": 14.2 }
}
```

---

## 12. Advanced Dashboard Configuration, Customization & Builder Metadata APIs (Phase 7)

*(All customization mutations operate exclusively on drafts with `expected_version` optimistic locking -> `409 OPTIMISTIC_LOCK_CONFLICT`, enforcing `ADMIN`/`EDITOR` permissions and leaving `VIEWER` requests pinned to immutable `published_revision_id` snapshots. `schema_version = 2`, depth `<= 6`, and UTF-8 size `<= 65536` bytes apply uniformly.)*

### Error Codes (Domain Diagnostics & Validation Responses)
- `INVALID_WIDGET_CONFIGURATION`, `INVALID_FIELD_BINDING`, `INVALID_RESPONSIVE_LAYOUT`, `INVALID_THEME_CONFIGURATION`, `INVALID_FILTER_MAPPING`, `INVALID_WIDGET_INTERACTION`, `INCOMPATIBLE_DATA_SOURCE`, `OPTIMISTIC_LOCK_CONFLICT`, `PUBLISHED_SNAPSHOT_IMMUTABLE`, `ARCHIVED_DATASET_SOURCE`, `RUNTIME_FILTER_COLUMN_NOT_ALLOWED`.

### Schema-Aware Dashboard Builder Metadata Endpoints
- **`GET /api/v1/projects/{project_id}/dashboard-builder/metadata` (`200 OK`)**: Actor role & capabilities, platform limits (`DASHBOARD_*`), default breakpoints, built-in theme presets, aggregation/filter catalogs, widget types, and project datasets (`ADMIN` / `EDITOR` / `VIEWER` as permitted via `INSPECT_DATA`).
- **`GET /api/v1/projects/{project_id}/dashboard-builder/datasets` (`200 OK`)**: Paginated active project datasets paired with completed `DatasetVersion` and `DatasetCleaningRun` summaries (batched; zero raw storage paths).
- **`GET /api/v1/datasets/{dataset_id}/versions/{version_id}/dashboard-fields` (`200 OK`, `?cleaning_run_id=`)**: Schema-aware columns classified into `eligible_measures`, `eligible_dimensions`, `eligible_temporal_fields`, and `identifier_columns` with per-column `supported_aggregations` and `supported_filter_operators`.
- **`GET /api/v1/dashboard-builder/widget-types` (`200 OK`, `?include_schemas=true`)** & **`GET /api/v1/dashboard-builder/widget-types/{widget_type}/schema` (`200 OK`)**: Metadata, grid bounds, defaults, supported presentation keys, and Pydantic JSON Schema for all 12 widget/chart types (`kpi`, `table`, `bar`, `line`, `area`, `pie`, `donut`, `histogram`, `scatter`, `heatmap`, `quality`, `text`).
- **`GET /api/v1/dashboard-builder/theme-presets` (`200 OK`)**: Built-in `minimal`, `professional`, `compact`, and `analytical` presets (`light`, `dark`, `system`).

### Draft Customization, Layout, Theme, Filter & Interaction Endpoints
- **`POST /api/v1/dashboards/{dashboard_id}/configuration/validate` (`200 OK`)**: Validates full proposed customization (`theme_config`, `layout_config`, `default_filters`, batch `widget_updates`, `interactions`) returning structured `ValidationIssueItem` diagnostics without modifying DB.
- **`POST /api/v1/dashboards/{dashboard_id}/configuration/preview` (`200 OK`)**: Validates proposed customization and executes bounded preview data for visible widgets without mutating drafts, revisions, or datasets.
- **`PATCH /api/v1/dashboards/{dashboard_id}/configuration` (`200 OK`)**: Atomically applies validated multi-part / multi-widget customization to draft (`expected_version`, creates 1 revision, rolls back cleanly on any error).
- **`POST /api/v1/dashboards/{dashboard_id}/layout/validate` (`200 OK`)** & **`PUT /api/v1/dashboards/{dashboard_id}/layout` (`200 OK`)**: Validates or atomically persists responsive `lg` (`12` cols), `md` (`4–12` cols, default `8`), and `sm` (`1–6` cols, default `1`) placements and per-breakpoint visibility overrides.
- **`POST /api/v1/dashboards/{dashboard_id}/theme/apply-preset` (`200 OK`)**: Preview (`preview_only: true`) or apply one built-in preset without affecting widgets or data sources.
- **`POST /api/v1/dashboards/{dashboard_id}/filters/validate` (`200 OK`)**: Validates cross-dataset mappings, operator allowlists, default coercion, and per-widget compatibility (`compatible_widget_ids`, `incompatible_widgets`).
- **`PUT /api/v1/dashboards/{dashboard_id}/interactions` (`200 OK`)**: Atomically validates and stores declarative widget interactions (rejecting self-filtering, cycles via DFS, excessive depth, unpermitted columns, and type mismatches).
- **`POST /api/v1/dashboards/{dashboard_id}/interactions/execute` (`200 OK`)**: Executes a configured `filter`, `drill_down`, or `reset` interaction via `dashboard_data_service` -> Phase 5 `filter_service`. `VIEWER` may invoke only against published revision snapshots (`?snapshot=published` / `PUBLISHED` dashboards).

```json
// Example PATCH /api/v1/dashboards/{dashboard_id}/configuration Request
{
  "expected_version": 2,
  "change_summary": "Apply analytical theme and KPI conditional thresholds",
  "theme_config": { "preset": "analytical", "mode": "light" },
  "widget_updates": [
    {
      "widget_id": "...",
      "display_options": {
        "subtitle": "FY Totals",
        "number_format": { "mode": "compact", "decimals": 1 }
      },
      "configuration": {
        "metric": { "column": "amount", "function": "SUM" },
        "conditional_thresholds": [{ "operator": "gte", "value": 1000.0, "tone": "positive" }]
      }
    }
  ]
}
```

```json
// Example POST /api/v1/dashboards/{dashboard_id}/interactions/execute Request
{
  "interaction_id": "region_select",
  "source_widget_id": "...",
  "selected_value": "North",
  "depth": 1
}
```

---

## 13. Dataset Versioning, Lifecycle Management & Draft Rebinding APIs (Phase 8)

*(New uploads default to `lifecycle_status = READY` and never auto-promote. Promotions, rollbacks, version archival, dataset archive/restore, retention evaluation, and deletion require `ADMIN` or workspace `OWNER` (`ProjectPermission.MANAGE_PROJECT_SETTINGS`); lifecycle audit history requires `ADMIN` or `EDITOR`; read inspection endpoints enforce `INSPECT_DATA` and redact draft dashboard identifiers/names when called by `VIEWER`.)*

### Phase 8 Error Codes
- `ACTIVE_VERSION_CONFLICT`, `INVALID_VERSION_TRANSITION`, `VERSION_NOT_ELIGIBLE`, `LIFECYCLE_CONCURRENCY_CONFLICT`, `VERSION_IN_USE`, `DATASET_ARCHIVED`, `DATASET_NOT_ARCHIVED`, `DATASET_HAS_DEPENDENCIES`, `DESTRUCTIVE_DELETE_DISABLED`, `INVALID_VERSION_COMPARISON`, `DRAFT_REBIND_INCOMPATIBLE`, `DASHBOARD_ARCHIVED`.

### Active Version, Promotion, Rollback & Version Archival
- **`GET /api/v1/datasets/{dataset_id}/active-version` (`200 OK`)**: Current dataset status, `lifecycle_revision`, `has_active_version`, active `DatasetVersionResponse`, and prior active version metadata (`ADMIN` / `EDITOR` / `VIEWER`).
- **`POST /api/v1/datasets/{dataset_id}/versions/{version_id}/promote` (`200 OK`)**: Body `{ reason?, expected_lifecycle_revision?, require_profile? }`. Validates artifacts, live SHA-256 checksum, eligibility, and optional profile requirement before atomically transitioning `prev_active -> SUPERSEDED` and `target -> ACTIVE`. Returns transition diagnostics and non-mutated `affected_draft_dashboards`.
- **`POST /api/v1/datasets/{dataset_id}/rollback` (`200 OK`)**: Body `{ target_version_id, reason?, expected_lifecycle_revision? }`. Non-destructive historical transition activating `target_version_id` without deleting newer versions, artifacts, analyses, or published dashboard revisions.
- **`POST /api/v1/datasets/{dataset_id}/versions/{version_id}/archive` (`200 OK`)**: Body `{ reason?, expected_lifecycle_revision? }`. Marks an inactive, non-published-snapshot-referenced version `ARCHIVED` while keeping underlying files and historical records intact.

### Comparison, Lineage, Dependencies & Audit History
- **`GET /api/v1/datasets/{dataset_id}/versions/compare?source_version_id=...&target_version_id=...` (`200 OK`)**: Bounded schema comparison (`<= VERSION_COMPARE_MAX_COLUMNS`), deterministic non-ambiguous rename suggestions, type/semantic/nullability/order changes, profile-based metric/missingness/quality diffs (marked explicitly unavailable when unprofiled), and cleaning/analysis lineage (`ADMIN` / `EDITOR` / `VIEWER`).
- **`GET /api/v1/datasets/{dataset_id}/versions/{version_id}/lineage` (`200 OK`)**: Full version provenance (`raw` metadata, analytical Parquet status, profile summary, cleaning runs, saved analyses, bound draft widgets, published dashboard revisions; redacts draft dashboard names/IDs for `VIEWER`).
- **`GET /api/v1/datasets/{dataset_id}/dependencies` (`200 OK`)** & **`GET /api/v1/datasets/{dataset_id}/versions/{version_id}/dependencies` (`200 OK`)**: Safe deletion/archival blocker counts plus draft widget & published revision references (draft identifiers redacted for `VIEWER`).
- **`GET /api/v1/datasets/{dataset_id}/lifecycle-events` (`200 OK`, `?event_type=&version_id=&limit=&offset=`)**: Paginated immutable `DatasetLifecycleEvent` audit log (`ADMIN` and `EDITOR` only; `403` for `VIEWER`).

### Dataset Archive, Restore, Retention, Protected Delete & Draft Rebinding
- **`POST /api/v1/datasets/{dataset_id}/archive` (`200 OK`)** & **`POST /api/v1/datasets/{dataset_id}/restore` (`200 OK`)**: Body `{ reason?, expected_lifecycle_revision? }`. Archives datasets safely without deleting files or published dashboards; restoration revalidates any preserved active version checksum and clears stale active pointers cleanly with a warning if corrupted.
- **`POST /api/v1/datasets/{dataset_id}/retention/evaluate` (`200 OK`)**: Evaluates `DATASET_ALLOW_DESTRUCTIVE_DELETE`, dependency blockers (`safe_to_delete`), and archival eligibility (`ADMIN` / workspace `OWNER`).
- **`DELETE /api/v1/datasets/{dataset_id}` (`200 OK` | `409 Conflict`)**: Blocked unless `DATASET_ALLOW_DESTRUCTIVE_DELETE=true` and zero dependent records (active version, extra versions, cleaning runs, saved analyses, widget bindings, published dashboard revisions, export jobs, or report audit events) exist; otherwise logs `DATASET_DELETION_BLOCKED` and leaves existing records untouched.
- **`POST /api/v1/dashboards/{dashboard_id}/rebind-sources` (`200 OK`)**: Body `{ dataset_id, target_version_id, target_cleaning_run_id?, widget_ids?, change_summary?, expected_version? }`. Explicitly rebinds matching draft dashboard widgets (`ADMIN` / `EDITOR`), validating schema compatibility atomically across all targeted widgets and recording a `DRAFT_SOURCE_REBOUND` event without modifying published snapshots.

```json
// Example POST /api/v1/datasets/{dataset_id}/versions/{version_id}/promote Request
{
  "reason": "Validated monthly schema refresh",
  "expected_lifecycle_revision": 1
}
```

```json
// Example POST /api/v1/dashboards/{dashboard_id}/rebind-sources Request
{
  "dataset_id": "...",
  "target_version_id": "...",
  "change_summary": "Update KPI widgets to v2 dataset snapshot",
  "expected_version": 2
}
```

---

## 14. Reports, Exports & Controlled Dashboard Sharing APIs (Phase 9)

*(All export routes verify tenant scope + `ProjectPermission.EXPORT_REPORT`; raw original CSV downloads additionally require `UPLOAD_DATASET` (`ADMIN`/`EDITOR`); draft dashboard exports require `CREATE_CUSTOMIZE_DASHBOARD` (`ADMIN`/`EDITOR`); share management (`create`, `list`, `get`, `revoke`) and audit log inspection / expired cleanup require `ADMIN` or workspace `OWNER`; public share endpoints authenticate exclusively via high-entropy revocable bearer capability tokens without exposing project/workspace/draft metadata.)*

### Phase 9 Error Codes
- `EXPORT_FORMAT_UNSUPPORTED`, `EXPORT_LIMIT_EXCEEDED`, `EXPORT_SOURCE_UNAVAILABLE`, `EXPORT_SOURCE_CHECKSUM_MISMATCH`, `EXPORT_JOB_NOT_READY`, `EXPORT_ARTIFACT_EXPIRED`, `EXPORT_ACCESS_DENIED`, `INVALID_EXPORT_CONFIGURATION`, `IDEMPOTENCY_KEY_CONFLICT`, `SHARE_NOT_FOUND`, `SHARE_REVOKED`, `SHARE_EXPIRED`, `SHARE_ACCESS_LIMIT_REACHED`, `SHARE_REVISION_UNAVAILABLE`, `RATE_LIMIT_EXCEEDED`.

### Dataset Exports, Analytical Reports & Preview
- **`POST /api/v1/datasets/{dataset_id}/exports/preview` (`200 OK`)**: Validates `version_id`, optional `cleaning_run_id`, `export_scope` (`raw_original` | `dataset_rows` | `analytical_report`), selected columns, filters, sorting, and format bounds, returning estimated rows/bytes and synchronous vs `background_local` recommendation without creating jobs or artifacts.
- **`POST /api/v1/datasets/{dataset_id}/exports` (`201 Created` | `202 Accepted`)**: Executes bounded exports (`csv`, `xlsx`, `pdf`) synchronously up to `EXPORT_MAX_SYNC_ROWS` or queues asynchronously via process-local FastAPI `BackgroundTasks` (`prefer_async=true` or above sync cap). Supports `idempotency_key` deduplication, formula-safe CSV/XLSX escaping, leading-zero preservation, and ALL 11 analytical report specs (`overview`, `numeric`, `categorical`, `grouped_aggregation`, `trend`, `correlation`, `distribution`, `outliers`, `relationships`, `quality`, `version_comparison`).

### Dashboard Exports & Unpublish
- **`POST /api/v1/dashboards/{dashboard_id}/exports` (`201 Created` | `202 Accepted`)**: Renders `published` or permitted `draft` dashboard snapshots across all 12 widget types (`kpi`, `table`, 8 `chart` types rendered via headless Matplotlib for PDF / tabularized for XLSX/CSV, `quality`, `text`) from an upfront-pinned revision/version. Enforces `VIEWER` restriction to `published` snapshots cleanly without exposing draft names or hidden widgets.
- **`POST /api/v1/dashboards/{dashboard_id}/unpublish` (`200 OK`)**: Transitions a published dashboard cleanly back to `DRAFT` (`PUBLISH_DASHBOARD`), immediately suspending active external share links while preserving historical revision snapshots.

### Export Jobs, Streaming Downloads & Retention
- **`GET /api/v1/projects/{project_id}/exports` (`200 OK`)** & **`GET /api/v1/exports/{export_id}` (`200 OK`)**: Inspect project export jobs (`VIEWER` excluded from `draft` dashboard and `raw_original` jobs); responses never contain internal `artifact_storage_key` paths.
- **`GET /api/v1/exports/{export_id}/download` (`200 OK` streaming)**: Re-authorizes requester, enforces `expires_at` (`410 EXPORT_ARTIFACT_EXPIRED` + deletes expired object), validates artifact SHA-256 checksum, audits `EXPORT_ARTIFACT_DOWNLOADED`, and streams bytes with sanitized `Content-Disposition`.
- **`POST /api/v1/exports/{export_id}/cancel` (`200 OK`)**: Cancels a `PENDING`/`PROCESSING` export job cleanly (`requester` or `ADMIN`/`OWNER`).
- **`POST /api/v1/projects/{project_id}/exports/cleanup-expired` (`200 OK`)**: Sweeps past-TTL completed export artifacts cleanly (`ADMIN`/`OWNER`).
- **`GET /api/v1/projects/{project_id}/report-audit-events` (`200 OK`)**: Read-only paginated access to append-only `ReportAuditEvent` history (`ADMIN`/`OWNER` only; `403` for `EDITOR`/`VIEWER`; no PUT/PATCH/DELETE endpoints exist).

### Controlled Dashboard Sharing
- **`POST /api/v1/dashboards/{dashboard_id}/shares` (`201 Created`)**: Creates a revocable share link pinned to `published_revision_id` (`ADMIN`/`OWNER` only on `PUBLISHED` dashboards). Returns `share_token` **once**; only `token_hash` is persisted.
- **`GET /api/v1/dashboards/{dashboard_id}/shares` (`200 OK`)**, **`GET /api/v1/dashboards/{dashboard_id}/shares/{share_id}` (`200 OK`)**, **`POST /api/v1/dashboards/{dashboard_id}/shares/{share_id}/revoke` (`200 OK`)**: Manage share links without ever returning raw tokens.
- **`GET /api/v1/shared/dashboards/{token}` (`200 OK`)**: Public rate-limited (`SHARE_PUBLIC_RATE_LIMIT_PER_MINUTE`) capability endpoint serving redacted pinned published dashboard metadata & live widget data (`TABLE` widgets capped at 25 rows; blocks revoked, expired, max-accessed, unpublished, archived-dashboard, or archived-source-dataset shares; never leaks `workspace_id`, `project_id`, `created_by`, or draft data).
- **`POST /api/v1/shared/dashboards/{token}/export` (`200 OK`)**: Bounded direct export (`pdf`/`xlsx`/`csv`) restricted strictly to `allow_exports = true` shares and their pinned revision.

---

## 15. Phase 11–12 Frontend Route Bindings

| Frontend Route | Purpose & Scope | Key Backend Endpoints Consumed |
|---|---|---|
| `/projects/:projectId/analytics`, `/analytics` | Analytics Studio, auto recommendations, 8 engines & history | `/datasets/{id}/versions/{vid}/analytics/*`, `/datasets/{id}/analytics/history`, `/{analysis_id}/result` |
| `/projects/:projectId/dashboards`, `/dashboards` | Project dashboards list, auto-recommend & auto-generate | `/projects/{pid}/dashboards`, `/recommend`, `/generate`, `/duplicate`, `/archive` |
| `/dashboards/:dashboardId` | Revision snapshots, publish/unpublish governance | `/dashboards/{id}`, `/revisions`, `/publish`, `/unpublish`, `/archive` |
| `/dashboards/:dashboardId/builder` | Interactive 12-widget builder, layout, theme, filters & `expected_version` locks | `/dashboard-builder/*`, `/dashboard-fields`, `/configuration/*`, `/layout/*`, `/theme/apply-preset`, `/filters/validate`, `/interactions`, `/widgets/*` |
| `/dashboards/:dashboardId/view` | Interactive draft/published dashboard viewer & cross-filtering | `/dashboards/{id}`, `/widgets/{wid}/data`, `/interactions/execute` |
| `/projects/:projectId/reports`, `/reports` | Dataset/analytical/dashboard exports, preview, downloads & audit log | `/datasets/{id}/exports/*`, `/dashboards/{id}/exports`, `/exports/*`, `/projects/{pid}/exports/*`, `/report-audit-events` |
| `/dashboards/:dashboardId/sharing` | One-time share link generation & revocation | `/dashboards/{id}/shares`, `/shares/{sid}/revoke` |
| `/shared/dashboards/:token`, `/shared/:token` | Unauthenticated isolated capability viewer & permitted export | `/shared/dashboards/{token}`, `/shared/dashboards/{token}/export` |
| `/tasks`, `/team/employees`, `/tasks/all`, `/tasks/workload`, `/tasks/review`, `/tasks/my`, `/tasks/:taskId` | Team & Task Management, Employee Directory, Workload, Review Queue & Lifecycle | `/workspaces/{wid}/tasks*`, `/projects/{pid}/tasks*`, `/tasks/{id}*` |
| `/notifications` | In-App Notification Center & Topbar Bell Polling | `/notifications`, `/notifications/unread`, `/notifications/unread-count`, `/notifications/{id}/read`, `/notifications/read-all` |

---

## 16. Team & Task Management & In-App Notification APIs (Task Phases 1–9)

*(Full Team & Task Management DTOs, state machine, RBAC matrix, and examples are maintained in [backend/TEAM_TASK_MANAGEMENT.md](../backend/TEAM_TASK_MANAGEMENT.md).)*

### Key Team & Task Endpoints
- **Queues, Summaries & Workloads**: `POST|GET /api/v1/workspaces/{workspace_id}/tasks`, `GET /api/v1/workspaces/{workspace_id}/tasks/{overdue|summary|workload}`, `GET /api/v1/workspaces/{workspace_id}/members/{user_id}/{tasks|workload}`, and mirrored `/api/v1/projects/{project_id}/...` endpoints.
- **Task Operations & Collaboration**: `GET|PATCH /api/v1/tasks/{task_id}`, `PATCH /api/v1/tasks/{task_id}/{assign|priority|deadline|progress|status}`, `POST /api/v1/tasks/{task_id}/{submit|review|approve|reject|cancel}`, `POST|GET /api/v1/tasks/{task_id}/comments`, `PATCH /api/v1/tasks/{task_id}/comments/{comment_id}`, `GET /api/v1/tasks/{task_id}/activity`.

### In-App Notification Endpoints (`/api/v1/notifications`)
- **`GET /api/v1/notifications` (`200 OK`)**: Query `workspace_id`, `notification_type` (`NotificationType`), `unread_only` (bool), `is_read` (bool; cannot combine `unread_only=true` with `is_read=true`), `limit` (`1..100`, default `20`), `offset` (`0..1_000_000`). Returns `{ items, meta, unread_count }`.
- **`GET /api/v1/notifications/unread` (`200 OK`)**: Lists unread notifications owned by the current actor in active workspaces/memberships.
- **`GET /api/v1/notifications/unread-count` (`200 OK`)**: Query optional `workspace_id`. Returns `{ unread_count, workspace_id }`.
- **`POST /api/v1/notifications/{notification_id}/read` (`200 OK`)**: Idempotently marks a single owned notification as read (`403` for another user's notification or inactive membership; `404` when missing).
- **`POST /api/v1/notifications/read-all` (`200 OK`)**: Optional `workspace_id` and `notification_type` via query params or JSON body (`ConfigDict(extra="forbid")`; conflicting query vs body values return `422`). Returns `{ marked_count, workspace_id, notification_type, read_at }`.

---

## 17. Operational Health & Diagnostics APIs (Task Phase 10)

*(All probes omit credentials, `DATABASE_URL`, internal filesystem paths, raw OS exception strings, user emails, and uploaded dataset contents.)*

- **`GET /health` (`200 OK`)**: Lightweight process liveness probe; does not query PostgreSQL or storage.
- **`GET /health/ready` (`200 OK` | `503 Service Unavailable`)**: Checks `database`, `storage`, `migrations`, `schema`, `exports`, `task_reminder_worker`, and `notifications`. Returns `503` when `database`, `storage`, or `schema` is unhealthy, or when an existing `alembic_version` table does not match application head. Disabled `task_reminder_worker` (`external_or_disabled` standby) does not cause `503`.
- **`GET /api/v1/health` (`200 OK`)**: Preserves legacy `{ status, timestamp, application, database, storage }` keys and attaches additive `diagnostics` (`OperationalDiagnosticsResponse`).
- **`GET /api/v1/health/diagnostics` (`200 OK`)**: Returns `{ status: "healthy" | "degraded" | "unavailable", service, version, environment, timestamp, uptime_seconds, components }`, reporting separate state, sanitized `detail`, optional `remediation`, and safe `metadata` for `api`, `database`, `migrations`, `schema`, `storage`, `background_workers`, `exports`, `task_reminder_worker`, and `notifications`.
- **Database Error Envelopes**: `OperationalError`/`InterfaceError` return `503 DATABASE_UNAVAILABLE`; generic `SQLAlchemyError` returns `500 DATABASE_ERROR` with sanitized messages and `request_id`.

---

## 18. Authentication, Employee Invitations & Session Management APIs (Phase 11)

*(See [docs/authentication.md](authentication.md) for environment setup, CLI bootstrap, and SMTP configuration. Refresh tokens are delivered exclusively via `HttpOnly` cookie and never returned in JSON payloads; activation/invitation/reset tokens are never exposed in HTTP responses.)*

- **`GET /api/v1/auth/status` (`200 OK`)**: Non-sensitive flags (`bootstrap_required`, `registration_enabled`, `email_verification_required`, `email_provider_configured`, `password_min_length`).
- **`POST /api/v1/auth/register` (`201 Created`)**: Registers normalized email with Argon2id hash (`409` duplicate, `422` weak password, `403` if self-registration disabled). Returns session immediately when verification is disabled; otherwise creates `activation` token and returns honest `email_delivery`.
- **`POST /api/v1/auth/activate` (`200 OK`)**: Consumes single-use `activation` token and marks user `active`.
- **`POST /api/v1/auth/login` (`200 OK`)**: Verifies Argon2id hash + lockout + active status; sets `HttpOnly` refresh cookie and returns short-lived Bearer JWT + `session_id` + `user`.
- **`POST /api/v1/auth/refresh` (`200 OK`)**: Rotates refresh cookie (or optional body `refresh_token`) atomically. Replaying a rotated token revokes the entire `family_id` (`401 REFRESH_TOKEN_REUSED`).
- **`POST /api/v1/auth/logout` (`200 OK`)** & **`POST /api/v1/auth/logout-all` (`200 OK`, auth)**: Revokes current or all active server sessions and clears refresh cookie.
- **`GET /api/v1/auth/me` (`200 OK`, auth)**: Returns authenticated `user`, `session_id`, and `auth_mode="jwt"`.
- **`POST /api/v1/auth/invitations` (`201 Created`, Workspace `OWNER`)**: Creates or reuses user + membership + single-use `invitation` token (`72h`). Never returns raw token.
- **`POST /api/v1/auth/invitations/accept` (`200 OK`)**: Consumes single-use `invitation` token, sets password, activates account, and starts authenticated session.
- **`POST /api/v1/auth/password-reset/request` (`200 OK`)**: Anti-enumeration response reporting honest `email_delivery` status without revealing account existence or tokens.
- **`POST /api/v1/auth/password-reset/confirm` (`200 OK`)**: Consumes single-use expiring reset token, updates password hash, resets lockout, and revokes all existing sessions.
- **`POST /api/v1/auth/change-password` (`200 OK`, auth)**: Verifies `current_password`, updates password hash, and revokes all other sessions.
