# ADR-0010: Schema-Versioned Dashboard Customization, Responsive Breakpoints, Theme Presets & Acyclic Widget Interactions

- **Status**: Accepted
- **Phase**: Phase 7 (Advanced Dashboard Configuration & Customization APIs)
- **Date**: 2026-12-20

## Context
Phase 6 established `Dashboard`, `DashboardWidget`, and `DashboardRevision` persistence, 12-column grid layout validation, published revision snapshots, and Phase 5 analytical execution. Phase 7 requires granular presentation styling, responsive viewport layouts (`lg`, `md`, `sm`), built-in theme presets, schema-aware builder discovery APIs, multi-dataset filter validation, declarative cross-widget interactions, and centralized pre-save validation/preview without fragmenting tables or losing draft/published isolation.

## Decision
1. **No Unnecessary DDL Migration (`0006_dashboards_engine` Preserved)**:
   - Audited `dashboards` (`layout_config`, `theme_config`, `default_filters`), `dashboard_widgets` (`configuration`, `display_options`), and `dashboard_revisions` (`layout_config`, `theme_config`, `default_filters`, `widgets_snapshot`).
   - All Phase 7 configuration extensions map directly into these existing JSON columns under strict Pydantic v2 `extra="forbid"` models carrying `schema_version = 2` alongside bounded depth (`DASHBOARD_MAX_CONFIG_DEPTH=6`) and UTF-8 byte-size (`DASHBOARD_MAX_CONFIG_BYTES=65536`) checks.
   - Declarative widget interactions persist inside their source widget's `display_options.interactions` so existing `DashboardRevision.widgets_snapshot` captures complete customization state atomically per revision without adding redundant join tables or breaking Phase 1–6 rows.
   - Backward compatibility transforms legacy Phase 6 `theme_config={"mode": "neutral"}` / omitted fields deterministically on validation without manual backfill scripts.
2. **Proportional Breakpoint Layouts & Safe Defaults (`lg`, `md`, `sm`)**:
   - `dashboard_layout_service.py` extends desktop `12`-column (`lg`) validation across tablet (`md`, default `8` cols) and mobile (`sm`, default `1` col, customizable `1..6` cols) breakpoints, scaling minimum spans proportionally when `columns < 12`, enforcing per-breakpoint collision checks, and keeping breakpoint-hidden widgets subject to source/config validation.
3. **Controlled Presentation Tokens & Zero Arbitrary Styling**:
   - `dashboard_theme_service.py` defines four built-in library-agnostic presets (`minimal`, `professional`, `compact`, `analytical` across `light`/`dark`/`system`), restricting tokens to `#RRGGBB` hex colors and allowlisted enums while rejecting HTML/CSS/script/template patterns.
4. **Acyclic Interaction Graph & Explicit Multi-Dataset Filters**:
   - `dashboard_interaction_service.py` treats enabled cross-widget interactions as a directed DAG, rejecting self-filter loops, cycles via 3-color DFS, path depths exceeding `DASHBOARD_MAX_INTERACTION_DEPTH` (`3`), unpermitted filter columns (`allowed_filter_columns` + mapped dashboard filters), and incompatible field semantic families (`number`/`date`/`boolean`/`text`). Execution runs exclusively through `dashboard_data_service` -> Phase 5 `filter_service`.
5. **Process-Local Builder Metadata Caching After Authorization**:
   - `dashboard_builder_service.py` batches project version/cleaning-run queries (avoiding N+1) and caches `/dashboard-fields` results ONLY after `resolve_analytical_source` verifies actor RBAC (`INSPECT_DATA`), keyed by `(workspace_id, project_id, dataset_id, version_id, cleaning_run_id, source_checksum_sha256, profile_id)`.

## Consequences
- **Positive**: Complete atomicity on multi-widget customization, zero leakage of post-publish draft theme/layout/filter/interaction edits into published `VIEWER` views, zero unnecessary DDL migrations, and full validation & builder discovery contracts ready for a future UI builder.
- **Negative**: Multi-worker deployments keep independent process-local 128-entry metadata/widget LRU caches; legacy Phase 6 DB rows remain `version=1` until touched or serialized through response normalization.
