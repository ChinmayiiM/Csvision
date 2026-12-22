# ADR-0006: Universal CSV Ingestion, Non-Lossy Type Inference, and DuckDB/Parquet Pipeline

- **Status**: Accepted
- **Phase**: Phase 3 (Universal CSV Ingestion & Processing Engine)
- **Date**: 2026-12-20

## Context
The platform must ingest arbitrary, domain-agnostic CSV files in bounded memory, preserve immutable originals, validate encodings/delimiters/structures reliably, avoid lossy type conversions on identifiers, and produce an analytical columnar representation (Parquet) without introducing an unnecessary distributed task queue in Phase 3.

## Decision
1. **Bounded Streaming & Content Verification**:
   - Uploads stream in 64 KB chunks to an isolated temporary directory, checking `.csv` extension, binary magic headers (ZIP/PDF/PNG/JPEG/EXE/ELF/Parquet/GZIP), NUL bytes, and `CSV_MAX_FILE_SIZE_BYTES` mid-stream before parsing.
   - Original filenames are sanitized strictly for metadata display; `StorageBackend` keys are server-generated UUID tenant paths (`workspaces/{wid}/projects/{pid}/datasets/{did}/versions/{vid}/raw.csv` and `data.parquet`).
2. **Strict Format Detection & Non-Lossy Inference**:
   - Encoding detection prioritizes UTF-8-BOM, strict UTF-8, and printable CP1252, rejecting undetectable/corrupt encodings cleanly instead of silently replacing characters.
   - Leading-zero integers (`^0[0-9]+$`), structural identifier column names (`id`, `*_id`, `*_code`, `sku`, `zip*`, etc.), mixed-type columns, and ambiguous `MM/DD` vs `DD/MM` dates remain `TEXT` to prevent lossy corruption.
3. **DuckDB Relational API + Chunked PyArrow Fallback**:
   - Primary CSV-to-ZSTD Parquet conversion uses DuckDB's Relational API (`conn.read_csv(...).to_parquet(...)`) with positional `dtype` lists and a 256 MB memory cap — eliminating dynamic SQL identifier construction.
   - When mixed late-row types or multi-format date columns trigger a DuckDB conversion error, `analytical_converter` falls back automatically to chunked Pandas + PyArrow `ParquetWriter`, preserving all rows as `TEXT` and updating `schema_metadata` to match.
4. **Synchronous Bounded Pipeline with Persistent Job Telemetry**:
   - Ingestion runs synchronously within the request lifecycle using bounded memory rather than an in-process `BackgroundTasks` worker or Redis/Celery queue, ensuring durable DB/storage completion or `FAILED` `DatasetProcessingJob` tracking before returning. Very large multi-hundred-MB files are bounded by `CSV_MAX_FILE_SIZE_BYTES` and documented for future async worker offloading if needed.

## Consequences
- **Positive**: Zero dynamic SQL injection risk, immutable raw CSV + ZSTD Parquet snapshots, traceable failed jobs without orphan datasets, and predictable bounded memory.
- **Negative**: Very large files near multi-hundred-MB limits hold the HTTP upload connection until Parquet conversion completes; future distributed queue integration can wrap `DatasetService` cleanly using the existing `DatasetProcessingJob` table.
