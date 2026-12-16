"""Pydantic v2 schemas for Phase 9 dataset/dashboard exports, reports & audit events."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.enums import (
    ExportFormat,
    ExportJobStatus,
    ExportSourceType,
    ReportAuditEventType,
)
from app.models.export_job import ExportJob
from app.schemas.analytics import (
    AggregationMetricSpec,
    FilterGroup,
    TrendGranularity,
    TrendMeasureSpec,
)


class PdfPageOptions(BaseModel):
    """Bounded PDF layout configuration."""

    model_config = ConfigDict(extra="forbid")

    orientation: Literal["portrait", "landscape"] = "portrait"
    page_size: Literal["letter", "a4"] = "letter"


class AnalyticalReportSpec(BaseModel):
    """Validated analytical report selection backed strictly by Phase 4/5/8 services."""

    model_config = ConfigDict(extra="forbid")

    report_type: Literal[
        "overview",
        "numeric",
        "categorical",
        "grouped_aggregation",
        "trend",
        "correlation",
        "distribution",
        "outliers",
        "relationships",
        "quality",
        "version_comparison",
    ]
    numeric_columns: list[str] | None = Field(default=None, min_length=1, max_length=50)
    include_identifiers: bool = False
    categorical_column: str | None = Field(default=None, min_length=1, max_length=128)
    top_n: int = Field(default=20, ge=1, le=200)
    group_by: list[str] | None = Field(default=None, min_length=1, max_length=5)
    metrics: list[AggregationMetricSpec] | None = Field(default=None, min_length=1, max_length=10)
    order_by: str | None = None
    order_direction: Literal["asc", "desc"] = "desc"
    max_rows: int = Field(default=200, ge=1, le=5000)
    date_column: str | None = Field(default=None, min_length=1, max_length=128)
    granularity: TrendGranularity = TrendGranularity.MONTH
    date_from: date | None = None
    date_to: date | None = None
    fill_missing_periods: bool = False
    correlation_columns: list[str] | None = Field(default=None, min_length=2, max_length=30)
    correlation_method: Literal["pearson", "spearman"] = "pearson"
    distribution_column: str | None = Field(default=None, min_length=1, max_length=128)
    bins: int = Field(default=10, ge=2, le=200)
    outlier_columns: list[str] | None = Field(default=None, min_length=1, max_length=20)
    outlier_method: Literal["iqr", "zscore"] = "iqr"
    focus_columns: list[str] | None = Field(default=None, min_length=1, max_length=20)
    target_version_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _validate_report_specific_fields(self) -> AnalyticalReportSpec:
        rt = self.report_type
        if rt == "categorical" and not self.categorical_column:
            raise ValueError("categorical_column is required for 'categorical' report.")
        if rt == "grouped_aggregation" and (not self.group_by or not self.metrics):
            raise ValueError("group_by and metrics are required for 'grouped_aggregation' report.")
        if rt == "trend" and (not self.date_column or not self.metrics):
            raise ValueError("date_column and metrics are required for 'trend' report.")
        if rt == "distribution" and not self.distribution_column:
            raise ValueError("distribution_column is required for 'distribution' report.")
        if rt == "version_comparison" and not self.target_version_id:
            raise ValueError("target_version_id is required for 'version_comparison' report.")
        return self


class DatasetExportRequest(BaseModel):
    """Request payload for previewing or generating dataset & analytical exports."""

    model_config = ConfigDict(extra="forbid")

    version_id: uuid.UUID
    cleaning_run_id: uuid.UUID | None = None
    export_scope: Literal["raw_original", "dataset_rows", "analytical_report"] = "dataset_rows"
    export_format: ExportFormat = ExportFormat.CSV
    selected_columns: list[str] | None = Field(default=None, min_length=1, max_length=200)
    filters: FilterGroup | None = None
    sort_by: str | None = Field(default=None, min_length=1, max_length=128)
    sort_order: Literal["asc", "desc"] = "asc"
    limit: int | None = Field(default=None, ge=1, le=1_000_000)
    report_title: str | None = Field(default=None, min_length=1, max_length=200)
    report_description: str | None = Field(default=None, max_length=2000)
    analytical_report: AnalyticalReportSpec | None = None
    pdf_options: PdfPageOptions = Field(default_factory=PdfPageOptions)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)
    prefer_async: bool = False

    @model_validator(mode="after")
    def _validate_scope_consistency(self) -> DatasetExportRequest:
        if self.export_scope == "raw_original":
            if self.export_format != ExportFormat.CSV:
                raise ValueError("Original raw dataset downloads only support 'csv' format.")
            if self.cleaning_run_id is not None:
                raise ValueError("raw_original exports cannot reference a cleaning_run_id.")
            if self.selected_columns or self.filters or self.sort_by or self.limit:
                raise ValueError(
                    "raw_original exports preserve the exact source file without filtering, "
                    "column selection, sorting, or truncation."
                )
        if self.export_scope == "analytical_report" and self.analytical_report is None:
            raise ValueError(
                "analytical_report specification is required when export_scope is "
                "'analytical_report'."
            )
        if self.export_scope != "analytical_report" and self.analytical_report is not None:
            raise ValueError(
                "analytical_report configuration is only permitted when export_scope is "
                "'analytical_report'."
            )
        return self


class DashboardExportRequest(BaseModel):
    """Request payload for exporting a published or permitted draft dashboard."""

    model_config = ConfigDict(extra="forbid")

    export_format: ExportFormat = ExportFormat.PDF
    snapshot: Literal["auto", "published", "draft"] = "auto"
    widget_ids: list[uuid.UUID] | None = Field(default=None, min_length=1, max_length=50)
    dashboard_filters: dict[str, Any] = Field(default_factory=dict)
    runtime_filters: FilterGroup | None = None
    orientation: Literal["portrait", "landscape"] = "landscape"
    page_size: Literal["letter", "a4"] = "letter"
    include_metadata: bool = True
    include_descriptions: bool = True
    strict_format_compatibility: bool = False
    report_title: str | None = Field(default=None, min_length=1, max_length=200)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)
    prefer_async: bool = False


class DatasetExportPreviewResponse(BaseModel):
    """Non-persisting validation, estimate, and routing summary prior to dataset export."""

    dataset_id: uuid.UUID
    version_id: uuid.UUID
    cleaning_run_id: uuid.UUID | None = None
    source_kind: str
    source_checksum_sha256: str
    export_scope: str
    report_type: str | None = None
    export_format: ExportFormat
    selected_columns: list[str]
    filter_summary: dict[str, Any]
    estimated_row_count: int
    estimated_size_bytes: int
    can_run_synchronously: bool
    recommended_execution_mode: str
    valid: bool
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


class ExportJobResponse(BaseModel):
    """Persisted export job state and safe download contract (never leaks storage paths)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    requested_by: uuid.UUID
    export_type: ExportSourceType
    report_type: str | None = None
    export_format: ExportFormat
    snapshot_mode: str | None = None
    dataset_id: uuid.UUID | None = None
    dataset_version_id: uuid.UUID | None = None
    cleaning_run_id: uuid.UUID | None = None
    dashboard_id: uuid.UUID | None = None
    dashboard_revision_id: uuid.UUID | None = None
    draft_version_number: int | None = None
    source_checksum_sha256: str | None = None
    config_hash: str
    report_title: str | None = None
    lineage_metadata: dict[str, Any]
    execution_mode: str
    status: ExportJobStatus
    progress: int
    error_code: str | None = None
    error_message: str | None = None
    output_filename: str
    content_type: str
    download_path: str | None = None
    artifact_size_bytes: int | None = None
    artifact_checksum_sha256: str | None = None
    row_count: int | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    expires_at: datetime | None = None
    expired_at: datetime | None = None
    cancelled_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_job(cls, job: ExportJob) -> ExportJobResponse:
        dl = (
            f"/api/v1/exports/{job.id}/download"
            if job.status == ExportJobStatus.COMPLETED and job.artifact_storage_key
            else None
        )
        return cls(
            id=job.id,
            workspace_id=job.workspace_id,
            project_id=job.project_id,
            requested_by=job.requested_by,
            export_type=job.export_type,
            report_type=job.report_type,
            export_format=job.export_format,
            snapshot_mode=job.snapshot_mode,
            dataset_id=job.dataset_id,
            dataset_version_id=job.dataset_version_id,
            cleaning_run_id=job.cleaning_run_id,
            dashboard_id=job.dashboard_id,
            dashboard_revision_id=job.dashboard_revision_id,
            draft_version_number=job.draft_version_number,
            source_checksum_sha256=job.source_checksum_sha256,
            config_hash=job.config_hash,
            report_title=job.report_title,
            lineage_metadata=dict(job.lineage_metadata or {}),
            execution_mode=job.execution_mode,
            status=job.status,
            progress=job.progress,
            error_code=job.error_code,
            error_message=job.error_message,
            output_filename=job.output_filename,
            content_type=job.content_type,
            download_path=dl,
            artifact_size_bytes=job.artifact_size_bytes,
            artifact_checksum_sha256=job.artifact_checksum_sha256,
            row_count=job.row_count,
            started_at=job.started_at,
            completed_at=job.completed_at,
            expires_at=job.expires_at,
            expired_at=job.expired_at,
            cancelled_at=job.cancelled_at,
            created_at=job.created_at,
            updated_at=job.updated_at,
        )


class ExportCleanupResponse(BaseModel):
    """Summary of expired export artifact cleanup in a project."""

    project_id: uuid.UUID
    expired_jobs_count: int
    deleted_artifacts_count: int


class ReportAuditEventResponse(BaseModel):
    """Immutable export and dashboard-sharing audit log record."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    event_type: ReportAuditEventType
    status: str
    actor_id: uuid.UUID | None = None
    share_id: uuid.UUID | None = None
    export_job_id: uuid.UUID | None = None
    dashboard_id: uuid.UUID | None = None
    dataset_id: uuid.UUID | None = None
    dataset_version_id: uuid.UUID | None = None
    dashboard_revision_id: uuid.UUID | None = None
    details: dict[str, Any] = Field(validation_alias="details_json")
    created_at: datetime


# Prevent unused import warnings for TrendMeasureSpec if inspected externally
__all__ = [
    "AnalyticalReportSpec",
    "DashboardExportRequest",
    "DatasetExportPreviewResponse",
    "DatasetExportRequest",
    "ExportCleanupResponse",
    "ExportJobResponse",
    "PdfPageOptions",
    "ReportAuditEventResponse",
    "TrendMeasureSpec",
]
