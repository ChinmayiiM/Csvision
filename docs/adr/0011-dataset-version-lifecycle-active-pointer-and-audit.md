# ADR-0011: Explicit Dataset Active-Version Pointer, Single-Active Constraints & Immutable Lifecycle Audit Log

- **Status**: Accepted
- **Phase**: Phase 8 (Dataset Versioning & Lifecycle Management Backend)
- **Date**: 2026-12-20

## Context
Phases 3–7 introduced immutable `DatasetVersion` artifacts (`raw.csv`, `data.parquet`), non-destructive `DatasetCleaningRun` outputs (`cleaned.parquet`), SHA-256-tracked `DatasetAnalysis` records, and immutable published `DashboardRevision` snapshots. Phase 8 requires explicit dataset active-version management (promotion, rollback, archival, deletion protection, comparison, lineage, and draft dashboard source rebinding) without auto-promoting newly uploaded versions, breaking Phase 1–7 APIs, or silently mutating saved analyses or published dashboards.

## Decision
1. **Explicit Active Pointer + Database-Enforced Single-Active Guarantee (`0007_dataset_lifecycle`)**:
   - Extend `datasets` with nullable `active_version_id` (enforced via `fk_datasets_active_version` referencing `(workspace_id, project_id, dataset_id, id)` on `dataset_versions` with `ondelete="RESTRICT"` and `use_alter=True`), `lifecycle_revision` (`INTEGER`, optimistic lock counter), `archived_at`, and `archived_by`.
   - Extend `dataset_versions` with `lifecycle_status` (`PENDING`, `PROCESSING`, `READY`, `ACTIVE`, `SUPERSEDED`, `FAILED`, `ARCHIVED`), `promoted_at`, `promoted_by`, `promotion_reason`, `superseded_at`, and `archived_at`.
   - Add a portable partial unique index `ix_dataset_versions_single_active_unique` on `dataset_versions(dataset_id)` filtered by `lifecycle_status = 'ACTIVE'`, enforced identically in PostgreSQL and SQLite alongside `fk_datasets_active_version`.
   - Uploads assign `READY` on completion (never auto-promoting to `ACTIVE`); promotion and rollback clear `datasets.active_version_id`, update `prev_active` -> `SUPERSEDED`, flush, set target -> `ACTIVE`, set `datasets.active_version_id`, and perform an atomic `UPDATE datasets ... WHERE lifecycle_revision = :expected` compare-and-swap under `FOR UPDATE` row locking and `(IntegrityError, OperationalError)` -> `409 LIFECYCLE_CONCURRENCY_CONFLICT`.
2. **Immutable Lifecycle Audit History (`dataset_lifecycle_events`)**:
   - Record `DATASET_CREATED`, `VERSION_UPLOADED`, `VERSION_PROMOTED`, `VERSION_ROLLED_BACK`, `VERSION_ARCHIVED`, `DATASET_ARCHIVED`, `DATASET_RESTORED`, `DATASET_DELETION_BLOCKED`, `DATASET_DELETED`, and `DRAFT_SOURCE_REBOUND` via composite tenant-scoped foreign keys (`ondelete="RESTRICT"`).
3. **Conservative Archival, Retention Evaluation & Deletion Protection**:
   - Archiving a dataset sets `DatasetStatus.ARCHIVED` while keeping historical reads (versions, active state, lineage, dependencies, published dashboards) intact and blocking new uploads, promotions/rollbacks, profiles, cleaning applies, saved analytics runs, and new widget bindings (`409 DATASET_ARCHIVED`).
   - `DELETE /api/v1/datasets/{dataset_id}` refuses execution by default (`DATASET_ALLOW_DESTRUCTIVE_DELETE=false` -> `409 DESTRUCTIVE_DELETE_DISABLED`) and even when enabled blocks if an active version, multiple versions, cleaning runs, saved analyses, widget bindings, or published dashboard snapshots exist (`409 DATASET_HAS_DEPENDENCIES`), logging `DATASET_DELETION_BLOCKED` for auditability.
4. **Explicit Non-Silent Draft Dashboard Source Rebinding**:
   - Dataset promotion and rollback never rebind existing draft widgets or published `DashboardRevision` snapshots; updated snapshots must be explicitly rebound on draft dashboards via `POST /api/v1/dashboards/{dashboard_id}/rebind-sources`, which atomically validates all targeted widget configurations against the destination version/cleaning run before persisting a new draft revision.
5. **Bounded Deterministic Version Comparison**:
   - `GET /api/v1/datasets/{dataset_id}/versions/compare` compares bounded schemas (`<= VERSION_COMPARE_MAX_COLUMNS`), separates ambiguous column renames from deterministic 1-to-1 same-type/same-identifier-classification renames (`SequenceMatcher >= 0.72`), returns explicit unavailability markers when completed Phase 4 profiles do not yet exist (`numeric_min_delta=None` for non-numeric bounds), and runs cleanly without reading unbounded Parquet data.

## Consequences
- **Positive**: Concurrent promotions/rollbacks cannot leave two `ACTIVE` versions; historical analyses, cleaned runs, and published dashboards remain reproducible; viewer dependency responses redact sensitive draft dashboard names; migration `0007` backfills existing Phase 3–7 `dataset_versions` (`completed -> READY`, `failed -> FAILED`) deterministically without data loss.
- **Negative**: `fk_datasets_active_version` introduces a circular reference between `datasets` and `dataset_versions` (`use_alter=True`), so test teardown helpers on SQLite (`tests/conftest.py`) clear `datasets.active_version_id = NULL` prior to `Base.metadata.drop_all()`.
