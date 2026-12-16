"""Pydantic schemas for dataset profiling and data quality reports."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.models.enums import ProfileStatus, QualitySeverity


class TopValueResponse(BaseModel):
    """Frequency entry for top values inside a column."""

    value: str
    count: int
    percentage: float


class ColumnProfileResponse(BaseModel):
    """Detailed statistical and formatting profile for a single column."""

    column_name: str
    inferred_type: str
    storage_type: str
    is_identifier_like: bool
    total_count: int
    non_null_count: int
    null_count: int
    missing_percentage: float
    distinct_count: int
    unique_percentage: float
    duplicate_value_count: int
    has_duplicate_values: bool
    min: Any = None
    max: Any = None
    mean: float | None = None
    median: float | None = None
    stddev: float | None = None
    sum: float | None = None
    q25: float | None = None
    q75: float | None = None
    p05: float | None = None
    p95: float | None = None
    iqr: float | None = None
    zero_count: int | None = None
    negative_count: int | None = None
    non_finite_count: int = 0
    true_count: int | None = None
    false_count: int | None = None
    min_length: int | None = None
    max_length: int | None = None
    avg_length: float | None = None
    empty_string_count: int = 0
    whitespace_only_count: int = 0
    leading_trailing_whitespace_count: int = 0
    null_like_token_count: int = 0
    long_text_count: int = 0
    type_conversion_failures: int = 0
    outlier_count: int = 0
    top_values: list[TopValueResponse] = []
    frequency_distribution: dict[str, int] | None = None


class QualityIssueResponse(BaseModel):
    """Structured data quality finding with stable issue code and remediation."""

    issue_code: str
    category: str
    severity: QualitySeverity
    column_name: str | None = None
    affected_row_count: int
    affected_percentage: float
    description: str
    suggested_remediation: str
    auto_cleanable: bool
    examples: list[str] = []


class DatasetProfileResponse(BaseModel):
    """Complete dataset-level and column-level profile response."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    dataset_id: uuid.UUID
    dataset_version_id: uuid.UUID
    status: ProfileStatus
    total_rows: int
    total_columns: int
    missing_cells: int
    missing_percentage: float
    empty_rows: int
    duplicate_rows: int
    duplicate_row_groups: int
    distinct_rows: int
    dataset_size_bytes: int
    analytical_size_bytes: int
    column_type_counts: dict[str, int]
    columns_with_issues: int
    issue_count: int
    column_profiles: list[ColumnProfileResponse]
    quality_issues: list[QualityIssueResponse]
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime


class QualitySummaryMeta(BaseModel):
    """Aggregated quality report counts."""

    total: int
    limit: int
    offset: int
    columns_with_issues: int
    severity_counts: dict[str, int]


class QualityReportResponse(BaseModel):
    """Paginated quality summary and issue list for a dataset version."""

    dataset_id: uuid.UUID
    dataset_version_id: uuid.UUID
    profile_id: uuid.UUID
    total_rows: int
    total_columns: int
    issues: list[QualityIssueResponse]
    meta: QualitySummaryMeta
