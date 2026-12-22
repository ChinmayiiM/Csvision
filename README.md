# Csvision – Multi-Project CSV & Workflow Platform

**Csvision** is a streamlined, multi-project CSV & workflow platform built with **FastAPI**, **PostgreSQL 16**, **SQLAlchemy 2.x**, **Alembic**, **DuckDB**, **React 18**, **Vite**, and **Bootstrap 5**.

> **Current Branch (`clean-role-ui`)**: Streamlined role-based workspace featuring three distinct UI themes (**Admin Console**, **Editor Studio**, **Read-Only View**), drag-and-drop CSV upload with instant preview & auto-activation, 1-click non-destructive data cleaning presets, bulk CSV-to-person task assignment, direct admin notifications (`POST /api/v1/notifications/send`), and real Argon2id + JWT + HttpOnly refresh-session authentication with development-only demo accounts.

---

## Three Distinct Role-Based Workspaces

| Role | Theme & Sidebar | Landing Page | Sidebar Items | Key Capabilities |
|---|---|---|---|---|
| **Admin** (`OWNER` / `ADMIN`) | **ADMIN CONSOLE** — Obsidian-Indigo dark sidebar | **Projects & Roles** (`/projects`) | 5 items: Projects & Roles, Workspaces & Team, Tasks & Alerts, CSV Datasets, Dashboards | Create/edit/archive projects, add/remove workspace members & switch `OWNER`/`MEMBER` inline, assign project roles (`ADMIN`/`EDITOR`/`VIEWER`), bulk-assign CSV datasets as tasks, approve/reject/remove tasks, send custom notifications |
| **Editor** (`EDITOR`) | **EDITOR STUDIO** — Forest-Teal dark sidebar | **My Tasks** (`/tasks/my`) | 3 items: My Tasks, CSV Datasets, Dashboards | Track & submit assigned tasks, drag-and-drop CSV upload with auto-preview & activation, 1-click non-destructive cleaning studio, live dashboard viewing & editing |
| **Viewer** (`VIEWER`) | **READ-ONLY VIEW** — Crisp White sidebar with Warm Amber accent | **Tasks To Do** (`/tasks/my`) | 2 items: Tasks To Do, Dashboards | Read-only checklist of assigned tasks and live published dashboards (`Read-Only` badge; all upload/edit/clean/create/delete controls hidden) |

All roles keep a live topbar **Notification Bell** for automatic task alerts and custom admin messages.

---

## Simplified Frontend Architecture

- **Removed Bloat**: Analytics Studio (`/analytics`), Reports & Exports (`/reports`), Platform Status sidebar tab (`/` redirects to each role's landing page while keeping `/api/v1/health` backend endpoint intact), separate `Team Overview`/`Employees`/`All Tasks`/`Workload`/`Review Queue`/`Notifications` sidebar links, and Dataset `Lineage`/`Compare`/`Dependencies`/`Events` tabs.
- **5-Tab Dataset Workspace** (`/datasets/:datasetId`): **Overview**, **Edit & Clean** (Admin/Editor only), **Data Profile**, **Quality**, **Versions**.
- **Typography**: `Plus Jakarta Sans` headings, `Inter` body copy, `JetBrains Mono` slugs & metrics.
- **1-Click CSV Upload** (`/projects/:projectId/datasets/upload`): Dropping a `.csv` file auto-fills the dataset name, runs a live backend preview immediately (columns, inferred types, first 6 rows), hides encoding/delimiter/header overrides under **Advanced options**, and provides a single **Upload & Activate CSV** button.
- **1-Click Cleaning Studio** (`Edit & Clean` tab): 5 plain-English preset cards (**Auto-Clean Everything**, **Remove Duplicates**, **Trim Extra Spaces**, **Fix Missing Values**, **Remove Blank Rows**) with instant before/after preview, removable chips, a single **Apply Changes** button (original CSV remains non-destructive), and a collapsible **Custom Column Edit** bar.

---

## Demo Login Credentials (`APP_ENV=development` Only)

When the backend starts with `APP_ENV=development`, an idempotent startup seed (`backend/app/services/demo_seed_service.py`) automatically ensures the **`Csvision Demo Workspace`**, **`Q1 Business Operations`** project, and three active accounts exist without overwriting existing records:

| Role | Email | Password | Workspace Role | Project Role |
|---|---|---|---|---|
| **Admin** | `admin@analytics.dev` | `Admin@1234` | `OWNER` | `ADMIN` |
| **Editor** | `editor@analytics.dev` | `Editor@1234` | `MEMBER` | `EDITOR` |
| **Viewer** | `viewer@analytics.dev` | `Viewer@1234` | `MEMBER` | `VIEWER` |

The split-screen **Login Page** includes color-coded **1-click Demo Admin / Editor / Viewer** buttons powered by real Argon2id + HS256 JWT + HttpOnly refresh-session authentication.

---

## Environment Setup

1. Copy example environment files (never commit real `.env` files):

```bash
cp .env.example .env
cp backend/.env.example backend/.env
cp frontend/.env.example frontend/.env
```

2. Set a strong `DATABASE_URL` and random `AUTH_JWT_SECRET_KEY` (minimum 32 chars) in `backend/.env`:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Keep `DEV_IDENTITY_ENABLED=false` (strictly forbidden outside `APP_ENV=test`) and `APP_ENV=development` locally to enable the idempotent demo seed. See [docs/authentication.md](docs/authentication.md) for authentication details.

---

## Local Development Startup

### 1. Database Migrations & Backend API

```bash
cd backend
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# Linux/macOS: source .venv/bin/activate
pip install -r requirements-dev.txt
alembic upgrade head
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

- Backend API: `http://localhost:8000`
- Swagger UI: `http://localhost:8000/docs`
- Health endpoint (kept intact): `GET http://localhost:8000/api/v1/health`

### 2. Frontend Dev Server

```bash
cd frontend
npm install
npm run dev
```

Frontend runs at `http://localhost:5173` and proxies `/api` and `/health` requests to `http://127.0.0.1:8000`.

### Docker Compose (Optional)

```bash
docker compose up --build
```

---

## Key Backend Endpoints Used

- **Authentication**: `/api/v1/auth/{status|register|activate|login|refresh|logout|logout-all|me|invitations|invitations/accept|password-reset/request|password-reset/confirm|change-password}`
- **Workspaces & Team**: `/api/v1/workspaces`, `/api/v1/workspaces/{workspace_id}/members` (`GET`, `POST`, `PATCH`, `DELETE`)
- **Projects & Roles**: `/api/v1/workspaces/{workspace_id}/projects`, `/api/v1/projects/{project_id}`, `/api/v1/projects/{project_id}/members` (`GET`, `POST`, `PATCH`, `DELETE`)
- **CSV Datasets, Profile, Quality & Cleaning**: `/api/v1/projects/{project_id}/datasets/{preview|upload}`, `/api/v1/datasets/{dataset_id}`, `/api/v1/datasets/{dataset_id}/versions/{version_id}/{profile|quality|cleaning/preview|cleaning/apply|promote}`
- **Dashboards & Live Viewer**: `/api/v1/projects/{project_id}/dashboards`, `/api/v1/dashboards/{dashboard_id}`, `/api/v1/dashboards/{dashboard_id}/builder`, `/api/v1/dashboards/{dashboard_id}/widgets/{widget_id}/data`, `/api/v1/dashboards/{dashboard_id}/shares`, `/api/v1/shared/dashboards/{token}`
- **Tasks & Alerts**: `/api/v1/workspaces/{workspace_id}/tasks`, `/api/v1/projects/{project_id}/tasks`, `/api/v1/tasks/{task_id}/{assign|progress|status|submit|approve|reject|cancel|comments|activity}`
- **Notifications**: `/api/v1/notifications`, `/api/v1/notifications/unread-count`, `/api/v1/notifications/{notification_id}/read`, `/api/v1/notifications/read-all`, **`POST /api/v1/notifications/send`** (Workspace Owner / Project Admin custom alerts)
- **Health**: `GET /health`, `GET /health/ready`, `GET /api/v1/health`, `GET /api/v1/health/diagnostics`

*(Existing Alembic migrations `0001`–`0012` remain completely intact; `ADMIN_MESSAGE` uses the existing `VARCHAR(48)` `notification_type` column.)*

---

## Verification Commands

### Backend

```bash
cd backend
ruff check app tests alembic
pytest -v
```

*(Tests run against isolated temporary SQLite databases by default. Set `TEST_DATABASE_URL` to verify against an isolated PostgreSQL 16 test database.)*

### Frontend

```bash
cd frontend
npm run build
npx eslint src --ignore-pattern "src/tests/**" --max-warnings 0
```
