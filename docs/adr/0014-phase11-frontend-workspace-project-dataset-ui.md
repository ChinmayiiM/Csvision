# ADR-0014: Phase 11 Frontend Architecture, Tenant Switching & Permission-Aware UI

- **Status**: Accepted
- **Phase**: Phase 11 (Frontend Foundation, Workspace, Project & Dataset Management UI)
- **Date**: 2026-12-21

## Context
Backend Phases 1–10 provide complete APIs for workspaces, projects, memberships, CSV preview/ingestion, DuckDB profiling, non-destructive cleaning, version lifecycle transitions, comparison, lineage, dependency evaluation, and audit logs. Phase 11 implements the React 18 / Vite frontend covering workspace, project, and dataset data-management workflows without introducing authentication or Phase 12 dashboard/report/sharing screens.

## Decision
1. **Lightweight React Context Over External State Libraries**:
   - Manage cross-cutting UI concerns via `WorkspaceContext` (`activeWorkspaceId`, `activeProjectId`, `workspaceEpoch`, URL/storage synchronization) and `ToastContext` without adding Redux or Zustand. Changing the active workspace increments `workspaceEpoch` and clears project/dataset selections and lists immediately to prevent stale cross-tenant flash.
2. **Backend-Authoritative RBAC & Cancellable API Requests**:
   - `apiClient` (`src/api/client.js`) attaches sanitized `X-Request-ID`, clears `Content-Type` automatically for `FormData`, supports `AbortController` `signal` propagation on page navigation/filter changes, and normalizes `401`/`403`/`404`/`409`/`413`/`422`/`500`/network/timeout errors without forging identity headers or duplicating backend business validation in React.
   - `ErrorAlert` consistently surfaces `403 FORBIDDEN`, `409` concurrency/dependency blockers (`blocking_reasons`), and `422` field validation diagnostics while `VIEWER` redaction counts returned by lineage/dependency APIs render transparently.
3. **Custom SVG Lineage Visualization & Code-Split Dataset Workspace**:
   - Built a lightweight domain-agnostic `LineageGraph` SVG component (`src/components/LineageGraph.jsx`) rather than adding a heavy external graph library, while code-splitting `DatasetsPage`, `CsvUploadPage`, and `DatasetWorkspacePage` (`React.lazy` + `Suspense`) to keep initial landing bundles small.

## Consequences
- **Positive**: Initial routes stay fast (`index` bundle ~283 KB), zero fake authentication or client role spoofing exists, all mutations require explicit user confirmation and backend verification, and all Phase 11 workflows run against real FastAPI endpoints.
- **Negative**: In-app toast/alert state is ephemeral; Chart.js and Vitest integration suites mock chart canvas elements in jsdom (`react-chartjs-2` mocked where canvas layout isn't supported), requiring real browser verification for visual layout and end-to-end canvas rendering.
