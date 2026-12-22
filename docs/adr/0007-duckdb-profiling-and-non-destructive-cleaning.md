# ADR-0007: DuckDB Profiling, Quality Validation, and Non-Destructive Cleaning Engine

- **Status**: Accepted
- **Phase**: Phase 4 (Data Profiling, Quality Validation & Non-Destructive Cleaning Engine)
- **Date**: 2026-12-20

## Context
Once datasets are ingested as immutable raw CSV (`raw.csv`) and typed analytical Parquet (`data.parquet`), the platform must profile arbitrary domain-agnostic schemas, detect data quality problems without falsely treating numeric identifiers as measurements, preview cleaning sequences without persisting changes, and write derived cleaned Parquet artifacts (`cleaned.parquet`) with full tenant isolation and lineage while leaving original Phase 3 artifacts untouched.

## Decision
1. **Bounded-Memory DuckDB Execution**:
   - Both profiling (`ProfilingService`) and cleaning (`CleaningService`) materialize `data.parquet` into isolated temporary scratch storage and operate via DuckDB SQL/Relational queries capped at `256 MB` (`threads=2`, spill directory under `CSV_TEMP_DIR`) rather than loading entire tables into Python lists or Pandas DataFrames.
   - Safe identifier and literal quoting (`quote_ident`, `quote_literal`) paired with `validate_columns_exist` prevents SQL injection and arbitrary expression evaluation from user-supplied column names or operation configs.
   - Batched column aggregate queries compute non-null/null counts, min/max/mean/median/stddev/quantiles, string lengths, empty/whitespace counts, and literal null-like token counts per scan without repeating full-table scans per metric.
2. **Identifier Preservation & Non-Coercive Null Semantics**:
   - Profiling uses Phase 3 `is_identifier_like` metadata so leading-zero or ID-like columns (`*_id`, `sku`, `zip`, etc.) never compute meaningless sums, averages, standard deviations, or IQR outlier flags.
   - Phase 3 DuckDB ingestion (`analytical_converter.py`) reads CSV fields as raw text with `na_values=[""]` and `allow_quoted_nulls=False`, coercing null tokens only on explicitly typed columns (`BIGINT`, `DOUBLE`, `BOOLEAN`, `DATE`, `TIMESTAMP`) while preserving literal `"NULL"` / `"N/A"` and quoted `""` in `TEXT` columns until the user configures explicit cleaning.
3. **Rule-Based Generic Quality Assessment**:
   - `quality_service.py` emits stable issue codes (`EMPTY_DATASET`, `EMPTY_ROWS`, `DUPLICATE_ROWS`, `EMPTY_COLUMN`, `CONSTANT_COLUMN`, `MISSING_VALUES`, `EMPTY_STRINGS`, `WHITESPACE_VALUES`, `LEADING_TRAILING_WHITESPACE`, `DUPLICATE_VALUES`, `TYPE_INCONSISTENCY`, `INVALID_NUMERIC_VALUES`, `INVALID_DATE_VALUES`, `INVALID_BOOLEAN_VALUES`, `UNUSUALLY_LONG_TEXT`, `POTENTIALLY_MALFORMED_EMAIL`, `POTENTIALLY_MALFORMED_URL`, `NUMERIC_OUTLIERS`) with consistent `INFO`–`CRITICAL` severity bands and `<= 5` truncated example values.
   - Duplicate row counts follow standard excess-row semantics (`total_rows - distinct_rows`), reported alongside `duplicate_row_groups`. Email/URL checks activate only as optional low-severity pattern checks when column names and content strongly suggest emails or URLs.
4. **Non-Destructive Derived Cleaning & Lineage (`DatasetCleaningRun`)**:
   - Cleaning previews execute over temporary DuckDB tables and never persist output artifacts or modify `raw.csv` or `data.parquet`.
   - `apply` persists a derived `cleaned.parquet` artifact under `workspaces/{wid}/projects/{pid}/datasets/{did}/versions/{vid}/cleaned/{run_id}/cleaned.parquet` via atomic `StorageBackend.save_stream`, tracked by `DatasetCleaningRun` (`PENDING` -> `PROCESSING` -> `COMPLETED` / `FAILED`) with canonical `config_hash`, `idempotency_key`, SHA-256 checksum, and `source_version_id`.
   - Partial unique indexes block duplicate concurrent active runs for the same `(source_version_id, config_hash)` and duplicate `idempotency_key` submissions within the same version.

## Consequences
- **Positive**: Raw CSVs and source analytical Parquet files remain bit-for-bit immutable; derived cleaning runs preserve traceable lineage; viewers cannot execute cleaning mutations or inspect non-completed runs; and partial artifacts are deleted if cleaning fails.
- **Negative**: Profiling and cleaning run synchronously within HTTP requests; cross-store PostgreSQL-and-filesystem atomicity uses compensating cleanup (`storage.delete` + `FAILED` run status) rather than two-phase commit; formal dataset-version promotion/rollback remains deferred to the versioning phase.
