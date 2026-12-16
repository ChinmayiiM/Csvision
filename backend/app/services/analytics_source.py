"""Explicit analytical source validation, checksum verification, and schema resolution."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import duckdb
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, NotFoundError
from app.models.dataset import Dataset
from app.models.dataset_cleaning_run import DatasetCleaningRun
from app.models.dataset_version import DatasetVersion
from app.models.enums import (
    CleaningRunStatus,
    DatasetStatus,
    VersionLifecycleStatus,
    VersionProcessingStatus,
)
from app.repositories.dataset_repository import DatasetRepository
from app.repositories.profiling_repository import ProfilingRepository
from app.services.permission_service import ActorIdentity, ProjectPermission
from app.services.scoping_service import resolve_project_access
from app.storage.base import StorageBackend
from app.utils.duckdb_helpers import quote_ident

_NUMERIC_STORAGE_TYPES = frozenset(
    {"BIGINT", "INTEGER", "SMALLINT", "TINYINT", "HUGEINT", "DOUBLE", "FLOAT", "DECIMAL"}
)
_TEMPORAL_STORAGE_TYPES = frozenset({"DATE", "TIMESTAMP", "TIMESTAMP WITH TIME ZONE"})


@dataclass(frozen=True, slots=True)
class ColumnDescriptor:
    """Reconciled Parquet column metadata combining schema inference and DuckDB types."""

    name: str
    inferred_type: str
    storage_type: str
    is_identifier_like: bool
    date_format: str | None = None

    @property
    def is_numeric_storage(self) -> bool:
        base = self.storage_type.upper().split("(")[0]
        return base in _NUMERIC_STORAGE_TYPES

    @property
    def is_numeric(self) -> bool:
        return self.is_numeric_storage or self.inferred_type in ("INTEGER", "DECIMAL")

    @property
    def is_temporal(self) -> bool:
        base = self.storage_type.upper().split("(")[0]
        return base in _TEMPORAL_STORAGE_TYPES or self.inferred_type in ("DATE", "DATETIME")

    @property
    def is_boolean(self) -> bool:
        return self.storage_type.upper() == "BOOLEAN" or self.inferred_type == "BOOLEAN"

    @property
    def is_text(self) -> bool:
        return not self.is_numeric and not self.is_temporal and not self.is_boolean

    def numeric_expr(self) -> str:
        """Safe SQL expression evaluating finite double values or NULL."""
        q = quote_ident(self.name)
        if self.is_numeric_storage:
            dbl = f"CAST({q} AS DOUBLE)"
            return f"CASE WHEN {q} IS NOT NULL AND isfinite({dbl}) THEN {dbl} ELSE NULL END"
        try_dbl = f"TRY_CAST(TRIM(CAST({q} AS VARCHAR)) AS DOUBLE)"
        return f"CASE WHEN {q} IS NOT NULL AND isfinite({try_dbl}) THEN {try_dbl} ELSE NULL END"

    def temporal_expr(self) -> str:
        """Safe SQL expression yielding TIMESTAMP / DATE values (UTC/naive consistent)."""
        q = quote_ident(self.name)
        base = self.storage_type.upper().split("(")[0]
        if base in ("DATE", "TIMESTAMP"):
            return q
        if base == "TIMESTAMP WITH TIME ZONE":
            return f"CAST({q} AT TIME ZONE 'UTC' AS TIMESTAMP)"
        if self.date_format and self.date_format not in ("%Y-%m-%d", "%Y/%m/%d"):
            fmt = self.date_format.replace("'", "''")
            return f"TRY_STRPTIME(TRIM(CAST({q} AS VARCHAR)), '{fmt}')"
        return f"TRY_CAST(TRIM(CAST({q} AS VARCHAR)) AS TIMESTAMP)"


@dataclass(frozen=True, slots=True)
class ResolvedAnalyticalSource:
    """Validated immutable analytical target (DatasetVersion or COMPLETED CleaningRun)."""

    workspace_id: uuid.UUID
    project_id: uuid.UUID
    dataset: Dataset
    version: DatasetVersion
    cleaning_run: DatasetCleaningRun | None
    source_kind: Literal["dataset_version", "cleaning_run"]
    storage_key: str
    source_checksum_sha256: str
    raw_csv_checksum_sha256: str
    schema_columns_raw: list[dict[str, object]]


def _resolve_source_on_dataset(
    db: Session,
    storage: StorageBackend,
    *,
    dataset: Dataset,
    version_id: uuid.UUID,
    cleaning_run_id: uuid.UUID | None,
) -> ResolvedAnalyticalSource:
    version = DatasetRepository.get_version_in_dataset(
        db,
        workspace_id=dataset.workspace_id,
        project_id=dataset.project_id,
        dataset_id=dataset.id,
        version_id=version_id,
    )
    if version is None:
        raise NotFoundError("Dataset version not found in this dataset.")
    if version.processing_status != VersionProcessingStatus.COMPLETED:
        raise ConflictError("Dataset version has not completed processing.")
    if not version.analytical_storage_key:
        raise ConflictError("Dataset version has no analytical Parquet representation.")

    if cleaning_run_id is not None:
        run = ProfilingRepository.get_cleaning_run_by_id(
            db,
            workspace_id=dataset.workspace_id,
            project_id=dataset.project_id,
            dataset_id=dataset.id,
            run_id=cleaning_run_id,
        )
        if run is None:
            raise NotFoundError("Cleaning run not found in this dataset.")
        if run.source_version_id != version.id:
            raise ConflictError(
                "Cleaning run does not belong to the requested dataset version.",
                details={
                    "code": "CLEANING_RUN_VERSION_MISMATCH",
                    "requested_version_id": str(version.id),
                    "cleaning_run_source_version_id": str(run.source_version_id),
                },
            )
        if run.status != CleaningRunStatus.COMPLETED or not run.output_storage_key:
            raise ConflictError(
                "Cleaning run is not completed and cannot be used as an analytical source.",
                details={
                    "code": "CLEANING_RUN_NOT_COMPLETED",
                    "status": run.status.value,
                },
            )
        obj_meta = storage.get_metadata(run.output_storage_key)
        if run.output_checksum_sha256 and obj_meta.sha256 != run.output_checksum_sha256:
            raise ConflictError(
                "Cleaned analytical artifact failed SHA-256 integrity verification.",
                details={
                    "code": "SOURCE_CHECKSUM_MISMATCH",
                    "cleaning_run_id": str(run.id),
                },
            )
        raw_cols = list((run.output_schema_metadata or {}).get("columns", []))
        return ResolvedAnalyticalSource(
            workspace_id=dataset.workspace_id,
            project_id=dataset.project_id,
            dataset=dataset,
            version=version,
            cleaning_run=run,
            source_kind="cleaning_run",
            storage_key=run.output_storage_key,
            source_checksum_sha256=run.output_checksum_sha256 or obj_meta.sha256,
            raw_csv_checksum_sha256=version.checksum_sha256,
            schema_columns_raw=raw_cols,
        )

    obj_meta = storage.get_metadata(version.analytical_storage_key)
    raw_cols = list((version.schema_metadata or {}).get("columns", []))
    return ResolvedAnalyticalSource(
        workspace_id=dataset.workspace_id,
        project_id=dataset.project_id,
        dataset=dataset,
        version=version,
        cleaning_run=None,
        source_kind="dataset_version",
        storage_key=version.analytical_storage_key,
        source_checksum_sha256=obj_meta.sha256,
        raw_csv_checksum_sha256=version.checksum_sha256,
        schema_columns_raw=raw_cols,
    )


def resolve_analytical_source(
    db: Session,
    actor: ActorIdentity,
    storage: StorageBackend,
    *,
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    cleaning_run_id: uuid.UUID | None,
    permission: ProjectPermission,
) -> ResolvedAnalyticalSource:
    """Resolve and validate tenant/dataset/version/cleaning-run lineage and source checksum."""
    dataset = DatasetRepository.get_dataset_by_id(db, dataset_id)
    if dataset is None:
        raise NotFoundError("Dataset not found.")

    resolve_project_access(
        db,
        actor,
        dataset.project_id,
        expected_workspace_id=dataset.workspace_id,
        permission=permission,
    )
    return _resolve_source_on_dataset(
        db,
        storage,
        dataset=dataset,
        version_id=version_id,
        cleaning_run_id=cleaning_run_id,
    )


def resolve_pinned_source_for_share(
    db: Session,
    storage: StorageBackend,
    *,
    expected_workspace_id: uuid.UUID,
    expected_project_id: uuid.UUID,
    dataset_id: uuid.UUID,
    version_id: uuid.UUID,
    cleaning_run_id: uuid.UUID | None,
) -> ResolvedAnalyticalSource:
    """Resolve analytical source strictly within a verified share's pinned tenant scope."""
    dataset = DatasetRepository.get_dataset_by_id(db, dataset_id)
    if dataset is None:
        raise NotFoundError("Shared widget source dataset is no longer available.")
    if dataset.workspace_id != expected_workspace_id or dataset.project_id != expected_project_id:
        raise ConflictError("Shared widget source violates tenant boundaries.")
    if dataset.status == DatasetStatus.ARCHIVED:
        raise ConflictError(
            "Source dataset is archived and unavailable on external share links.",
            details={"code": "SHARE_REVISION_UNAVAILABLE"},
        )
    resolved = _resolve_source_on_dataset(
        db,
        storage,
        dataset=dataset,
        version_id=version_id,
        cleaning_run_id=cleaning_run_id,
    )
    if resolved.version.lifecycle_status == VersionLifecycleStatus.ARCHIVED:
        raise ConflictError(
            "Source dataset version is archived and unavailable on external share links.",
            details={"code": "SHARE_REVISION_UNAVAILABLE"},
        )
    return resolved


def inspect_parquet_descriptors(
    conn: duckdb.DuckDBPyConnection,
    parquet_path: Path,
    schema_columns_raw: list[dict[str, object]],
) -> tuple[list[ColumnDescriptor], dict[str, ColumnDescriptor]]:
    """Inspect Parquet schema with DuckDB DESCRIBE and merge inferred column semantics."""
    describe_rows = conn.execute(
        "DESCRIBE SELECT * FROM read_parquet(?)",
        [str(parquet_path)],
    ).fetchall()

    meta_by_name = {str(entry["name"]): entry for entry in schema_columns_raw if "name" in entry}
    descriptors: list[ColumnDescriptor] = []
    by_name: dict[str, ColumnDescriptor] = {}
    for row in describe_rows:
        col_name = str(row[0])
        storage_type = str(row[1])
        meta = meta_by_name.get(col_name, {})
        inferred_type = str(meta.get("inferred_type") or _infer_fallback_type(storage_type))
        is_identifier_like = bool(meta.get("is_identifier_like", False))
        date_format = str(meta["date_format"]) if meta.get("date_format") else None
        desc = ColumnDescriptor(
            name=col_name,
            inferred_type=inferred_type,
            storage_type=storage_type,
            is_identifier_like=is_identifier_like,
            date_format=date_format,
        )
        descriptors.append(desc)
        by_name[col_name] = desc
    return descriptors, by_name


def _infer_fallback_type(storage_type: str) -> str:
    upper = storage_type.upper().split("(")[0]
    if upper in ("BIGINT", "INTEGER", "SMALLINT", "TINYINT", "HUGEINT"):
        return "INTEGER"
    if upper in ("DOUBLE", "FLOAT", "DECIMAL"):
        return "DECIMAL"
    if upper == "BOOLEAN":
        return "BOOLEAN"
    if upper == "DATE":
        return "DATE"
    if upper.startswith("TIMESTAMP"):
        return "DATETIME"
    return "TEXT"
