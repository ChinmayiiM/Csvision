"""Pydantic schemas for datasets, dataset versions, preview, and processing jobs."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import (
    DatasetStatus,
    JobStatus,
    VersionLifecycleStatus,
    VersionProcessingStatus,
)


class CsvDiagnosticResponse(BaseModel):
    """Parsing warning or structural validation error item."""

    code: str
    message: str
    row_number: int | None = None
    column_name: str | None = None


class ColumnSchemaResponse(BaseModel):
    """Inferred structural descriptor for one CSV column."""

    name: str
    inferred_type: str
    confidence: float
    nullable: bool
    is_identifier_like: bool = False
    date_format: str | None = None
    notes: list[str] = Field(default_factory=list)


class DatasetPreviewResponse(BaseModel):
    """Non-persisted CSV inspection and schema inference preview."""

    model_config = ConfigDict(populate_by_name=True)

    filename: str
    detected_encoding: str
    detected_delimiter: str
    has_header: bool
    column_count: int
    row_count_sampled: int
    sample_rows: list[dict[str, str]]
    detected_schema: list[ColumnSchemaResponse] = Field(alias="schema")
    warnings: list[CsvDiagnosticResponse]
    errors: list[CsvDiagnosticResponse]
    can_import: bool


class DatasetResponse(BaseModel):
    """Serialized logical dataset metadata."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    name: str
    description: str | None
    status: DatasetStatus
    active_version_id: uuid.UUID | None = None
    lifecycle_revision: int = 1
    archived_at: datetime | None = None
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime


class DatasetVersionResponse(BaseModel):
    """Serialized immutable dataset version metadata (never exposes storage keys/paths)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    dataset_id: uuid.UUID
    version_number: int
    original_filename: str
    file_size: int
    checksum_sha256: str
    detected_encoding: str
    detected_delimiter: str
    has_header: bool
    row_count: int | None
    column_count: int | None
    schema_metadata: dict[str, Any] | None
    warnings_metadata: list[dict[str, Any]] | None
    processing_status: VersionProcessingStatus
    lifecycle_status: VersionLifecycleStatus = VersionLifecycleStatus.READY
    promoted_at: datetime | None = None
    promoted_by: uuid.UUID | None = None
    promotion_reason: str | None = None
    superseded_at: datetime | None = None
    archived_at: datetime | None = None
    quality_summary: dict[str, Any] | None = None
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime


class DatasetProcessingJobResponse(BaseModel):
    """Serialized dataset ingestion job status and error telemetry."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    dataset_id: uuid.UUID | None
    dataset_version_id: uuid.UUID | None
    status: JobStatus
    progress: int
    error_code: str | None
    error_message: str | None
    started_at: datetime | None
    completed_at: datetime | None
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime


class DatasetUploadResponse(BaseModel):
    """Combined response returned upon successful CSV upload and ingestion."""

    dataset: DatasetResponse
    version: DatasetVersionResponse
    job: DatasetProcessingJobResponse
