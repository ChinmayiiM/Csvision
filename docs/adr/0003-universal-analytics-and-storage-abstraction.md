# ADR-0003: Streaming Storage Abstraction and Universal Analytics Strategy

- **Status**: Accepted (Storage implemented in Phase 1; CSV/Analytics in Phases 4–6)
- **Phase**: Phase 1 (Project Foundation and Architecture)
- **Date**: 2026-12-20

## Context
Uploaded CSVs may be large and belong to arbitrary business domains. Original uploaded files must remain immutable, memory usage must stay bounded, and local filesystem storage in development must transition cleanly to cloud object storage in production.

## Decision
1. **Storage Abstraction (`app/storage/`)**:
   - Define `StorageBackend` with streaming methods (`save_stream`, `open_stream`, `exists`, `get_metadata`, `delete`, `healthcheck`).
   - Implement `LocalFilesystemStorage` using chunked I/O, atomic temp-file writes, SHA-256 checksum computation during ingestion, strict key sanitization, and `Path.is_relative_to` + symlink resolution checks to prevent path traversal.
   - Factory `get_storage_backend()` selects the backend from configuration (`STORAGE_BACKEND`) and explicitly rejects unimplemented backends (e.g., `s3`) rather than providing fake stubs.
2. **Universal Analytical Separation (Phases 4–6)**:
   - Raw CSVs remain untouched; normalized analytical versions will be written as Parquet and queried via DuckDB/Pandas using inferred semantic metadata rather than hardcoded column names.

## Consequences
- Zero memory spikes during file persistence and strict protection against path traversal.
- Clean swap-in point for S3/GCS/Azure Blob object storage in future phases.
