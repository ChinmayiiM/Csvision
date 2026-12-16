"""Pydantic v2 request and response schemas for Phase 5 analytical engines."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.enums import AnalysisStatus, AnalysisType


class FilterOperator(StrEnum):
    """Allowlisted filter comparison operators (never arbitrary SQL)."""

    EQUALS = "equals"
    NOT_EQUALS = "not_equals"
    GREATER_THAN = "greater_than"
    GREATER_THAN_OR_EQUAL = "greater_than_or_equal"
    LESS_THAN = "less_than"
    LESS_THAN_OR_EQUAL = "less_than_or_equal"
    CONTAINS = "contains"
    STARTS_WITH = "starts_with"
    ENDS_WITH = "ends_with"
    IN = "in"
    NOT_IN = "not_in"
    IS_NULL = "is_null"
    IS_NOT_NULL = "is_not_null"
    BETWEEN = "between"


class AggregationFunction(StrEnum):
    """Allowlisted aggregation functions evaluated deterministically in DuckDB."""

    COUNT = "COUNT"
    COUNT_DISTINCT = "COUNT_DISTINCT"
    SUM = "SUM"
    AVG = "AVG"
    MIN = "MIN"
    MAX = "MAX"
    MEDIAN = "MEDIAN"
    STDDEV = "STDDEV"
    VARIANCE = "VARIANCE"


class TrendGranularity(StrEnum):
    """Supported time truncation granularities."""

    DAY = "day"
    WEEK = "week"
    MONTH = "month"
    QUARTER = "quarter"
    YEAR = "year"


class FilterRule(BaseModel):
    """Single column predicate with explicit operator and typed parameter value(s)."""

    column: str = Field(min_length=1, max_length=255)
    operator: FilterOperator
    value: Any = None
    values: list[Any] | None = None
    case_sensitive: bool = False


class FilterGroup(BaseModel):
    """Bounded boolean grouping of filter rules and nested sub-groups."""

    logic: Literal["AND", "OR"] = "AND"
    conditions: list[FilterRule | FilterGroup] = Field(min_length=1, max_length=25)


FilterGroup.model_rebuild()


class BaseAnalyticsRequest(BaseModel):
    """Common source-selection and persistence fields across analytical endpoints."""

    cleaning_run_id: uuid.UUID | None = None
    analysis_name: str | None = Field(default=None, min_length=1, max_length=200)
    save_result: bool = True
    idempotency_key: str | None = Field(default=None, min_length=4, max_length=128)


class AutoAnalysisRequest(BaseAnalyticsRequest):
    """Request automatic dataset classification, starter analyses, and recommendations."""

    max_recommendations: int = Field(default=10, ge=1, le=20)


class NumericAnalysisRequest(BaseAnalyticsRequest):
    """Request deterministic numerical summaries across eligible numeric columns."""

    columns: list[str] | None = Field(default=None, min_length=1, max_length=30)
    allow_identifier_metrics: bool = False
    filters: FilterGroup | None = None


class CategoricalAnalysisRequest(BaseAnalyticsRequest):
    """Request bounded frequency breakdowns and cardinality summaries."""

    columns: list[str] | None = Field(default=None, min_length=1, max_length=20)
    top_n: int = Field(default=15, ge=1, le=50)
    filters: FilterGroup | None = None


class AggregationMetricSpec(BaseModel):
    """Single metric expression inside a grouped aggregation query."""

    column: str | None = Field(default=None, min_length=1, max_length=255)
    function: AggregationFunction
    alias: str | None = Field(default=None, min_length=1, max_length=80)

    @model_validator(mode="after")
    def validate_column_requirement(self) -> AggregationMetricSpec:
        if self.function != AggregationFunction.COUNT and not self.column:
            raise ValueError(
                f"Column is required for aggregation function '{self.function.value}'."
            )
        return self


class GroupedAggregationRequest(BaseAnalyticsRequest):
    """Request multi-column grouped aggregations with validated filters and sorting."""

    group_by: list[str] = Field(min_length=1, max_length=5)
    metrics: list[AggregationMetricSpec] = Field(min_length=1, max_length=10)
    filters: FilterGroup | None = None
    sort_by: str | None = Field(default=None, min_length=1, max_length=80)
    sort_order: Literal["asc", "desc"] = "desc"
    limit: int = Field(default=100, ge=1, le=500)
    offset: int = Field(default=0, ge=0)
    include_percentage: bool = True


class TrendMeasureSpec(BaseModel):
    """Single numeric/count aggregation evaluated per time bucket."""

    column: str | None = Field(default=None, min_length=1, max_length=255)
    function: Literal["COUNT", "COUNT_DISTINCT", "SUM", "AVG", "MIN", "MAX", "MEDIAN"]
    alias: str | None = Field(default=None, min_length=1, max_length=80)

    @model_validator(mode="after")
    def validate_column_requirement(self) -> TrendMeasureSpec:
        if self.function != "COUNT" and not self.column:
            raise ValueError(f"Column is required for trend function '{self.function}'.")
        return self


class TrendAnalysisRequest(BaseAnalyticsRequest):
    """Request explicit date-based time-series analysis across one or more measures."""

    date_column: str = Field(min_length=1, max_length=255)
    granularity: TrendGranularity = TrendGranularity.MONTH
    measures: list[TrendMeasureSpec] = Field(min_length=1, max_length=8)
    group_by_column: str | None = Field(default=None, min_length=1, max_length=255)
    date_range_start: date | datetime | None = None
    date_range_end: date | datetime | None = None
    missing_periods: Literal["omit", "null", "zero"] = "omit"
    filters: FilterGroup | None = None
    max_series: int = Field(default=10, ge=1, le=25)


class CorrelationAnalysisRequest(BaseAnalyticsRequest):
    """Request Pearson/Spearman correlation matrix across numeric columns."""

    columns: list[str] | None = Field(default=None, min_length=2, max_length=12)
    method: Literal["pearson", "spearman", "both"] = "both"
    min_sample_size: int = Field(default=5, ge=3, le=1000)
    filters: FilterGroup | None = None


class DistributionAnalysisRequest(BaseAnalyticsRequest):
    """Request histogram (numeric) or frequency (categorical) distribution analysis."""

    column: str = Field(min_length=1, max_length=255)
    bins: int = Field(default=10, ge=2, le=50)
    top_n: int = Field(default=20, ge=1, le=50)
    filters: FilterGroup | None = None


class OutlierAnalysisRequest(BaseAnalyticsRequest):
    """Request deterministic IQR/Z-score anomaly summary over numeric columns."""

    columns: list[str] | None = Field(default=None, min_length=1, max_length=20)
    method: Literal["iqr", "zscore", "both"] = "both"
    iqr_multiplier: float = Field(default=1.5, gt=0.0, le=10.0)
    zscore_threshold: float = Field(default=3.0, gt=0.5, le=10.0)
    min_observations: int = Field(default=5, ge=3, le=1000)
    filters: FilterGroup | None = None


class RelationshipDiscoveryRequest(BaseAnalyticsRequest):
    """Request deterministic candidate relationship discovery across columns."""

    max_relationships: int = Field(default=20, ge=1, le=50)
    min_correlation: float = Field(default=0.3, ge=0.05, le=0.99)
    min_eta_squared: float = Field(default=0.05, ge=0.01, le=0.99)
    filters: FilterGroup | None = None


class DatasetAnalysisResponse(BaseModel):
    """Public metadata view of a persisted analytical run (never exposes storage keys)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    dataset_id: uuid.UUID
    source_version_id: uuid.UUID
    source_cleaning_run_id: uuid.UUID | None = None
    analysis_type: AnalysisType
    analysis_name: str
    analysis_config: dict[str, Any]
    source_checksum_sha256: str
    engine_name: str
    engine_version: str
    status: AnalysisStatus
    result_metadata: dict[str, Any] | None = None
    error_code: str | None = None
    error_message: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime


class DatasetAnalysisResultResponse(BaseModel):
    """Stored result payload and lineage retrieved for a completed DatasetAnalysis."""

    analysis: DatasetAnalysisResponse
    result: dict[str, Any]


class DatasetAnalysisExecutionResponse(BaseModel):
    """Response returned directly by POST analytical endpoints."""

    analysis: DatasetAnalysisResponse | None = None
    persisted: bool
    source_kind: Literal["dataset_version", "cleaning_run"]
    source_version_id: uuid.UUID
    source_cleaning_run_id: uuid.UUID | None = None
    source_checksum_sha256: str
    result: dict[str, Any]


class AnalyticsOverviewResponse(BaseModel):
    """Available analytical capabilities, column roles, and recent saved runs."""

    dataset_id: uuid.UUID
    source_version_id: uuid.UUID
    source_cleaning_run_id: uuid.UUID | None = None
    source_kind: Literal["dataset_version", "cleaning_run"]
    source_checksum_sha256: str
    available_analysis_types: list[str]
    column_classifications: dict[str, list[dict[str, Any]]]
    saved_analyses: list[DatasetAnalysisResponse]
    total_saved: int
