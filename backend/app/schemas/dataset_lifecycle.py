"""Pydantic v2 schemas for Phase 8 dataset versioning, transitions, comparison, lineage & audit."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import (
    DatasetStatus,
    LifecycleEventType,
    VersionLifecycleStatus,
)
from app.schemas.dataset import DatasetVersionResponse


class VersionPromotionRequest(BaseModel):
    """Promote an eligible dataset version to become the dataset's sole ACTIVE version."""

    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, min_length=1, max_length=255)
    expected_lifecycle_revision: int | None = Field(default=None, ge=1)
    require_profile: bool | None = None


class VersionRollbackRequest(BaseModel):
    """Roll back the active version of a dataset cleanly to an eligible historical version."""

    model_config = ConfigDict(extra="forbid")

    target_version_id: uuid.UUID
    reason: str | None = Field(default=None, min_length=1, max_length=255)
    expected_lifecycle_revision: int | None = Field(default=None, ge=1)


class VersionArchiveRequest(BaseModel):
    """Archive an inactive, unreferenced dataset version while preserving source artifacts."""

    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, min_length=1, max_length=255)
    expected_lifecycle_revision: int | None = Field(default=None, ge=1)


class DatasetArchiveRequest(BaseModel):
    """Archive a dataset cleanly without destroying artifacts or published snapshots."""

    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, min_length=1, max_length=255)
    expected_lifecycle_revision: int | None = Field(default=None, ge=1)


class DatasetRestoreRequest(BaseModel):
    """Restore an archived dataset to active operation and revalidate its active pointer."""

    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, min_length=1, max_length=255)
    expected_lifecycle_revision: int | None = Field(default=None, ge=1)


class DraftSourceRebindRequest(BaseModel):
    """Explicitly rebind draft dashboard widgets from one dataset version to another."""

    model_config = ConfigDict(extra="forbid")

    dataset_id: uuid.UUID
    target_version_id: uuid.UUID
    target_cleaning_run_id: uuid.UUID | None = None
    widget_ids: list[uuid.UUID] | None = Field(default=None, max_length=24)
    change_summary: str = Field(
        default="Rebound draft widgets to updated dataset version",
        min_length=1,
        max_length=255,
    )
    expected_version: int | None = Field(default=None, ge=1)


class ActiveVersionResponse(BaseModel):
    """Current active version state and prior active history summary for a dataset."""

    dataset_id: uuid.UUID
    dataset_status: DatasetStatus
    lifecycle_revision: int
    has_active_version: bool
    active_version: DatasetVersionResponse | None = None
    previous_active_version_id: uuid.UUID | None = None
    previous_active_version_number: int | None = None


class VersionValidationDiagnostic(BaseModel):
    """Structured pre-promotion/pre-rollback validation item."""

    code: str
    severity: Literal["ERROR", "WARNING", "INFO"]
    message: str


class VersionValidationSummary(BaseModel):
    """Pre-activation validation report distinguishing blockers, warnings & info checks."""

    eligible: bool
    artifacts_present: bool
    checksum_verified: bool
    hard_failures: list[VersionValidationDiagnostic] = []
    warnings: list[VersionValidationDiagnostic] = []
    info: list[VersionValidationDiagnostic] = []


class DependencyDashboardItem(BaseModel):
    """Scoped dashboard reference (role-filtered so viewers never see draft metadata)."""

    dashboard_id: uuid.UUID
    name: str
    status: str
    widget_count: int
    bound_version_ids: list[uuid.UUID] = []


class DependencyPublishedRevisionItem(BaseModel):
    """Published revision snapshot dependency preserving immutable historical bindings."""

    dashboard_id: uuid.UUID
    dashboard_name: str
    revision_id: uuid.UUID
    revision_number: int
    published_at: datetime | None = None
    bound_version_ids: list[uuid.UUID] = []


class VersionTransitionResponse(BaseModel):
    """Atomic promotion or rollback outcome preserving prior bindings and lineage."""

    event_id: uuid.UUID
    operation: Literal["promote", "rollback"]
    dataset_id: uuid.UUID
    lifecycle_revision: int
    previous_active_version: DatasetVersionResponse | None = None
    active_version: DatasetVersionResponse
    validation: VersionValidationSummary
    warnings: list[str] = []
    affected_draft_dashboards_count: int = 0
    affected_draft_dashboards: list[DependencyDashboardItem] = []
    transitioned_at: datetime


class VersionComparisonSummaryItem(BaseModel):
    """Version summary header inside version comparison."""

    id: uuid.UUID
    version_number: int
    original_filename: str
    processing_status: str
    lifecycle_status: VersionLifecycleStatus
    row_count: int | None
    column_count: int | None
    checksum_sha256: str
    profile_id: uuid.UUID | None = None
    created_at: datetime


class VersionComparisonResponse(BaseModel):
    """Bounded structural, statistical, quality & lineage diff between two dataset versions."""

    dataset_id: uuid.UUID
    source_version: VersionComparisonSummaryItem
    target_version: VersionComparisonSummaryItem
    structural_diff: dict[str, Any]
    statistics_diff: dict[str, Any]
    quality_diff: dict[str, Any]
    lineage_diff: dict[str, Any]
    bounded: dict[str, Any]
    warnings: list[str] = []


class VersionLineageResponse(BaseModel):
    """End-to-end version lineage graph without exposing raw storage keys or paths."""

    dataset_id: uuid.UUID
    version_id: uuid.UUID
    version_number: int
    lifecycle_status: VersionLifecycleStatus
    processing_status: str
    raw_upload: dict[str, Any]
    processing_jobs: list[dict[str, Any]]
    profile: dict[str, Any] | None = None
    cleaning_runs: list[dict[str, Any]]
    analyses: list[dict[str, Any]]
    dashboard_widgets: list[dict[str, Any]]
    published_dashboard_revisions: list[DependencyPublishedRevisionItem]
    redacted_draft_widget_count: int = 0
    missing_stages: list[str] = []


class DatasetDependenciesResponse(BaseModel):
    """Comprehensive dependency report for a dataset or specific dataset version."""

    dataset_id: uuid.UUID
    dataset_status: DatasetStatus
    version_id: uuid.UUID | None = None
    has_active_version: bool
    safe_to_delete: bool
    blocking_reasons: list[str] = []
    summary: dict[str, int]
    draft_dashboards: list[DependencyDashboardItem] = []
    redacted_draft_dashboards_count: int = 0
    published_dashboard_revisions: list[DependencyPublishedRevisionItem] = []
    cleaning_runs_count: int = 0
    analyses_count: int = 0
    lifecycle_event_count: int = 0


class DatasetArchiveResponse(BaseModel):
    """Response returned when archiving a dataset cleanly."""

    dataset_id: uuid.UUID
    status: DatasetStatus
    lifecycle_revision: int
    archived_at: datetime
    event_id: uuid.UUID
    active_version_preserved: uuid.UUID | None = None
    dependencies: DatasetDependenciesResponse


class DatasetRestoreResponse(BaseModel):
    """Response returned when restoring an archived dataset cleanly."""

    dataset_id: uuid.UUID
    status: DatasetStatus
    lifecycle_revision: int
    active_version_id: uuid.UUID | None = None
    active_version_valid: bool = True
    warnings: list[str] = []
    event_id: uuid.UUID


class DatasetRetentionEvaluationResponse(BaseModel):
    """Dry-run deletion & retention eligibility assessment."""

    dataset_id: uuid.UUID
    dataset_status: DatasetStatus
    destructive_delete_enabled: bool
    eligible_for_permanent_delete: bool
    recommended_action: Literal["preserve", "archive", "delete_eligible"]
    blocking_reasons: list[str] = []
    dependencies: DatasetDependenciesResponse


class DatasetDeleteResponse(BaseModel):
    """Controlled deletion outcome."""

    dataset_id: uuid.UUID
    deleted: bool
    action_taken: str
    message: str


class DatasetLifecycleEventResponse(BaseModel):
    """Immutable lifecycle audit event DTO."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    dataset_id: uuid.UUID
    version_id: uuid.UUID | None = None
    event_type: LifecycleEventType
    actor_id: uuid.UUID
    reason: str | None = None
    previous_state: dict[str, Any]
    resulting_state: dict[str, Any]
    metadata: dict[str, Any] = Field(validation_alias="metadata_json")
    created_at: datetime
