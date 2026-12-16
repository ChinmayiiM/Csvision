"""Pydantic schemas for non-destructive cleaning operations, preview, and runs."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import CleaningRunStatus

ALLOWED_CLEANING_DATE_FORMATS: tuple[str, ...] = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%m/%d/%Y",
    "%d/%m/%Y",
    "%m-%d-%Y",
    "%d-%m-%Y",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y/%m/%d %H:%M:%S",
)


class TrimWhitespaceOp(BaseModel):
    """Trim leading and trailing whitespace on selected or all string columns."""

    op: Literal["trim_whitespace"]
    columns: list[str] | None = Field(default=None, min_length=1)


class NormalizeWhitespaceOp(BaseModel):
    """Collapse repeated internal whitespace and trim edges on string columns."""

    op: Literal["normalize_whitespace"]
    columns: list[str] | None = Field(default=None, min_length=1)


class EmptyToNullOp(BaseModel):
    """Convert empty strings and whitespace-only values to SQL NULL."""

    op: Literal["empty_to_null"]
    columns: list[str] | None = Field(default=None, min_length=1)


class NormalizeNullTokensOp(BaseModel):
    """Explicitly convert configured null-like tokens (e.g., N/A, unknown) to SQL NULL."""

    op: Literal["normalize_null_tokens"]
    columns: list[str] | None = Field(default=None, min_length=1)
    tokens: list[str] = Field(
        default_factory=lambda: ["N/A", "NA", "NULL", "null", "None", "unknown"],
        min_length=1,
        max_length=50,
    )
    case_sensitive: bool = False


class NormalizeCaseOp(BaseModel):
    """Apply explicit case normalization to selected string columns."""

    op: Literal["normalize_case"]
    columns: list[str] = Field(min_length=1)
    case_mode: Literal["lower", "upper", "title"]


class RemoveDuplicatesOp(BaseModel):
    """Remove exact duplicate rows across all columns or an explicit column subset."""

    op: Literal["remove_duplicates"]
    subset_columns: list[str] | None = Field(default=None, min_length=1)
    keep: Literal["first", "last"] = "first"


class RemoveEmptyRowsOp(BaseModel):
    """Remove rows where every column is NULL or whitespace-only."""

    op: Literal["remove_empty_rows"]


class DropEmptyColumnsOp(BaseModel):
    """Remove explicitly selected columns verified to be 100% empty."""

    op: Literal["drop_empty_columns"]
    columns: list[str] = Field(min_length=1)


class CastColumnTypeOp(BaseModel):
    """Convert an explicitly selected column to a supported scalar type."""

    op: Literal["cast_column_type"]
    column: str = Field(min_length=1)
    target_type: Literal["INTEGER", "DECIMAL", "BOOLEAN", "DATE", "DATETIME", "TEXT"]
    mode: Literal["safe", "strict"] = "safe"
    date_format: str | None = None

    @field_validator("date_format")
    @classmethod
    def validate_date_format(cls, value: str | None) -> str | None:
        if value is not None and value not in ALLOWED_CLEANING_DATE_FORMATS:
            raise ValueError(
                "Unsupported date_format. Allowed formats: "
                + ", ".join(ALLOWED_CLEANING_DATE_FORMATS)
            )
        return value


class HandleOutliersOp(BaseModel):
    """Flag, clip, or remove numeric outliers using the IQR fence method."""

    op: Literal["handle_outliers"]
    column: str = Field(min_length=1)
    method: Literal["iqr"] = "iqr"
    action: Literal["flag", "clip", "remove"] = "flag"
    iqr_multiplier: float = Field(default=1.5, gt=0.0, le=10.0)
    flag_column_name: str | None = Field(default=None, min_length=1, max_length=120)


CleaningOperation = Annotated[
    TrimWhitespaceOp
    | NormalizeWhitespaceOp
    | EmptyToNullOp
    | NormalizeNullTokensOp
    | NormalizeCaseOp
    | RemoveDuplicatesOp
    | RemoveEmptyRowsOp
    | DropEmptyColumnsOp
    | CastColumnTypeOp
    | HandleOutliersOp,
    Field(discriminator="op"),
]


class CleaningRequest(BaseModel):
    """Ordered list of validated cleaning operations to preview or apply."""

    operations: list[CleaningOperation] = Field(min_length=1, max_length=50)
    idempotency_key: str | None = Field(default=None, min_length=4, max_length=128)


class ConversionFailureDetail(BaseModel):
    """Details of values that could not be converted during cast_column_type."""

    column: str
    target_type: str
    mode: str
    failed_count: int
    preserved_original: bool
    examples: list[str] = []


class OperationResultDetail(BaseModel):
    """Execution telemetry for one step in the ordered cleaning pipeline."""

    step_index: int
    op: str
    rows_before: int
    rows_after: int
    columns_before: int
    columns_after: int
    cells_modified: int = 0
    rows_removed: int = 0
    columns_removed: int = 0
    columns_added: int = 0
    nulls_added: int = 0
    nulls_removed: int = 0
    outliers_affected: int = 0
    notes: list[str] = []


class CleaningSummaryResponse(BaseModel):
    """Aggregate before/after impact summary for a cleaning preview or applied run."""

    before_rows: int
    after_rows: int
    before_columns: int
    after_columns: int
    rows_removed: int
    columns_removed: int
    columns_added: int
    cells_modified: int
    nulls_added: int
    nulls_removed: int
    duplicates_removed: int
    conversion_failures: list[ConversionFailureDetail] = []
    operations: list[OperationResultDetail] = []
    warnings: list[str] = []
    errors: list[str] = []
    safe_to_apply: bool


class CleaningPreviewResponse(BaseModel):
    """Non-persisted cleaning preview output with bounded sample rows."""

    dataset_id: uuid.UUID
    source_version_id: uuid.UUID
    summary: CleaningSummaryResponse
    output_schema: list[dict[str, Any]]
    sample_rows: list[dict[str, Any]]


class DatasetCleaningRunResponse(BaseModel):
    """Serialized cleaning execution record (never exposes physical storage keys)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    dataset_id: uuid.UUID
    source_version_id: uuid.UUID
    status: CleaningRunStatus
    config_hash: str
    idempotency_key: str | None
    cleaning_config: dict[str, Any]
    cleaning_summary: dict[str, Any] | None
    input_row_count: int | None
    input_column_count: int | None
    output_row_count: int | None
    output_column_count: int | None
    output_file_size: int | None
    output_checksum_sha256: str | None
    output_schema_metadata: dict[str, Any] | None
    error_code: str | None
    error_message: str | None
    started_at: datetime | None
    completed_at: datetime | None
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime


class CleaningRunSampleResponse(BaseModel):
    """Bounded server-side sample read from a completed cleaned Parquet artifact."""

    run_id: uuid.UUID
    dataset_id: uuid.UUID
    source_version_id: uuid.UUID
    total_rows: int
    limit: int
    offset: int
    columns: list[str]
    rows: list[dict[str, Any]]
