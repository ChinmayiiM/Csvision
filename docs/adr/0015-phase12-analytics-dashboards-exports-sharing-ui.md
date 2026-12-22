# ADR 0015 — Phase 12 Frontend Architecture for Analytics Studio, Interactive Dashboards, Exports & Sharing

- **Status**: Accepted
- **Date**: 2026-12-21
- **Phase**: Phase 12 — Analytics Studio, Interactive Dashboard Builder, Reports, Exports & Sharing Frontend

## Context

Backend Phases 5–9 expose deterministic DuckDB analytics, automatic dashboard generation, schema-versioned 12-widget customization, optimistic concurrency locking, CSV/XLSX/PDF export pipelines, and revocable capability-based dashboard share links. Phase 11 built the React 18 / Vite application shell, multi-tenant context, reusable UI primitives, and dataset management workflows.

Phase 12 completes the remaining data analytics, dashboarding, reporting, and public sharing frontend modules without introducing client-side numerical re-computation, business-domain assumptions, premature authentication screens, or backend modifications.

## Architectural Decisions

1. **Authoritative Backend Calculation & Discovery Metadata**:
   - All numeric summaries, aggregations, trends, correlations, distributions, outlier fences, relationships, widget series, and export estimates come verbatim from Phase 5–9 backend APIs.
   - `DashboardBuilderPage` fetches project datasets (`GET /dashboard-builder/datasets`), field eligibility roles (`GET /versions/{vid}/dashboard-fields`), and theme presets (`GET /dashboard-builder/theme-presets`) dynamically rather than hardcoding column heuristics in browser UI code.
2. **Unified 12-Widget Renderer & Zero Unnecessary Packages**:
   - `WidgetRenderer.jsx` standardizes loading skeletons/spinners, isolated per-widget error banners (so one failed widget never crashes sibling widgets), archived-source indicators, number/null formatting, Chart.js charts (`Bar`, `Line`, `Pie`, `Doughnut`, `Scatter`), accessible tabular `Heatmap`, `Table`, `KPI`, `Quality`, and XSS-safe plain-text `Text` cards.
   - Grid positioning and widget ordering reuse CSS Grid + controlled numeric/reorder UI controls rather than pulling in heavy drag-and-drop npm dependencies.
3. **Optimistic Concurrency Conflict Preservation (`409`)**:
   - Interactive builder saves pass `expected_version` and preserve all unsaved local draft edits in memory whenever a `409 OPTIMISTIC_LOCK_CONFLICT` occurs, presenting explicit `"Keep Local Edits & Refresh Lock"` and `"Discard Edits & Reload"` actions instead of overwriting user edits.
4. **Public Capability Route Isolation & Token Security**:
   - `/shared/dashboards/:token` and `/shared/:token` mount outside `WorkspaceProvider` and `AppShell` in `AppRouter.jsx`, preventing anonymous shared views from calling tenant workspace APIs or rendering tenant chrome.
   - `DashboardSharingPage.jsx` displays the one-time returned `share_token` in transient React state only, never persisting raw tokens into `localStorage`, `sessionStorage`, or telemetry logs.
5. **Exact Enum & Payload Fidelity**:
   - Client validators and state filters adhere strictly to backend Pydantic contracts (`VersionProcessingStatus` lowercase `'completed'`, lowercase `widget_type`/`chart_type`, `POST /filters/validate` array body, JSON-serialized query parameters for runtime `filters`/`dashboard_filters`, and `downloadBinary` / `downloadBinaryPost` blob streaming).

## Consequences

- **Positive**: Zero backend schema or API changes required; clean separation between authenticated/dev-identity tenant pages and capability-only public shares; full Vitest + React Testing Library coverage (37 passing tests across 10 suites) and zero-warning ESLint + production Vite bundles.
- **Deferred cleanly to Phase 13**: Authentication screens (login, registration, Argon2id credentials, JWT access/refresh lifecycle).
