# ADR-0008: Universal Automatic Analytics Engine, Validated Filter AST, and Explicit Source Lineage

- **Status**: Accepted
- **Phase**: Phase 5 (Universal Automatic Analytics & Intelligence Engine)
- **Date**: 2026-12-20

## Context
The platform requires a reusable, domain-agnostic analytical engine that can automatically classify arbitrary tabular schemas, recommend appropriate statistical/grouping/time-series operations, execute validated ad-hoc aggregations and correlations over DuckDB Parquet sources without client SQL injection, and persist lineage-tracked results against either an original `DatasetVersion` (`data.parquet`) or a completed `DatasetCleaningRun` (`cleaned.parquet`).

## Decision
1. **Explicit Source Selection & Composite Tenant Foreign Keys (`DatasetAnalysis`)**:
   - Analytical execution always targets an explicit `DatasetVersion` (`source_kind="dataset_version"`) or an explicitly selected `COMPLETED` `DatasetCleaningRun` (`source_kind="cleaning_run"`). Incomplete or cross-version cleaning runs are rejected.
   - `dataset_analyses` enforces both `fk_dataset_analyses_tenant_version` and `fk_dataset_analyses_tenant_cleaning_run` (backed by `uq_cleaning_runs_tenant_ids`), storing canonical `config_hash`, `source_checksum_sha256`, DuckDB `engine_version`, `idempotency_key`, and status (`PENDING -> PROCESSING -> COMPLETED / FAILED`).
   - Bounded results (`<= ANALYTICS_INLINE_RESULT_MAX_BYTES`, default 256 KB) store directly in `result_payload` JSON; larger payloads stream automatically to `StorageBackend` (`result.json`) under server-controlled tenant keys (`result_storage_key`), never exposed via REST APIs.
2. **Modular DuckDB Engines & Timeout Protection**:
   - Domain calculation logic is split cleanly into `filter_service.py`, `aggregation_service.py`, `trend_service.py`, `correlation_service.py`, `distribution_service.py`, `anomaly_service.py`, `relationship_service.py`, and `analytics_service.py`.
   - Every DuckDB query executes inside `duckdb_connection` (`256 MB` memory limit) and `execute_duckdb_fetchall` (`threading.Timer` calling `conn.interrupt()` after `ANALYTICS_QUERY_TIMEOUT_SECONDS`) using `quote_ident` + positional `?` parameter binding.
3. **Parameterized Bounded Filter AST**:
   - Arbitrary client SQL expressions are forbidden. Filtering compiles a validated AST (`FilterGroup` / `FilterRule`) across 14 allowlisted operators (`equals`, `not_equals`, `greater_than`, `greater_than_or_equal`, `less_than`, `less_than_or_equal`, `contains`, `starts_with`, `ends_with`, `in`, `not_in`, `is_null`, `is_not_null`, `between`), enforcing nesting depth (`<= 3`), leaf rule count (`<= 25`), IN-list length (`<= 100`), string length (`<= 500`), finite numeric checks, and temporal normalization.
4. **Domain-Agnostic Intelligence & Statistical Safeguards**:
   - Numeric identifiers (`is_identifier_like=True`) remain excluded by default from arithmetic metrics (`SUM`, `AVG`, `MEDIAN`, `STDDEV`, `VARIANCE`), correlations, histograms, and outlier detection.
   - Relationship discovery pairs Pearson/Spearman correlations (`CORR` + tie-aware rank correlation), categorical-numeric ANOVA variance explained ($\eta^2 = SSB / SST$), temporal coverage checks, and co-missingness Jaccard overlap cleanly without domain hardcoding, LLM calls, or causation claims.
   - Temporal trends document deterministic `naive_utc` timestamp interpretation and require explicit selection for `missing_periods` (`omit`, `null`, `zero`), bounded to 1,000 generated period buckets.

## Consequences
- **Positive**: Safe arbitrary-dataset analysis over immutable `data.parquet` or `cleaned.parquet` artifacts; Phase 6 dashboard generation can consume saved `DatasetAnalysis` results and `/analytics/auto` configurations directly; full RBAC separates `ADMIN`/`EDITOR` analysis execution from `VIEWER` completed-result inspection.
- **Negative**: Analytical requests execute synchronously within the API worker up to `ANALYTICS_QUERY_TIMEOUT_SECONDS`; future distributed job execution can wrap `DatasetAnalysis` cleanly without schema changes.
