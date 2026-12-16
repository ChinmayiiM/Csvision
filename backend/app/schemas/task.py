"""Pydantic schemas for Team & Task Management endpoints and workload analytics."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.enums import (
    MembershipStatus,
    ProjectRole,
    TaskEventType,
    TaskPriority,
    TaskResourceType,
    TaskStatus,
    TaskType,
    UserStatus,
    WorkspaceRole,
)
from app.schemas.common import PaginatedResponse


def _strip_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _ensure_utc_datetime(value: datetime | None, *, field_name: str = "due_at") -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        raise ValueError(f"{field_name} must include a timezone offset or 'Z' (UTC).")
    return value.astimezone(UTC)


def _normalize_title(value: str) -> str:
    cleaned = " ".join(value.strip().split())
    if len(cleaned) < 2:
        raise ValueError("Task title must be at least 2 non-whitespace characters.")
    if len(cleaned) > 200:
        raise ValueError("Task title must not exceed 200 characters.")
    return cleaned


class TaskActorSummary(BaseModel):
    """Minimal user identity projection attached to task responses."""

    model_config = ConfigDict(from_attributes=True)

    user_id: uuid.UUID
    email: str
    full_name: str
    status: UserStatus


class TaskCreateRequest(BaseModel):
    """Request payload for creating a general or analytics-linked task."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "title": "Audit Q4 CSV schema anomalies",
                "description": "Review missing category values and approve cleaned dataset.",
                "task_type": "ANALYTICS",
                "priority": "HIGH",
                "due_at": "2026-12-31T18:00:00Z",
                "resource_type": "DATASET",
                "resource_id": "11111111-1111-1111-1111-111111111111",
            }
        },
    )

    title: str = Field(min_length=2, max_length=200, description="Concise task title.")
    description: str | None = Field(
        default=None, max_length=4000, description="Optional task instructions or acceptance notes."
    )
    task_type: TaskType = TaskType.GENERAL
    priority: TaskPriority = TaskPriority.MEDIUM
    project_id: uuid.UUID | None = Field(
        default=None,
        description="Target project UUID (omit for workspace-level GENERAL tasks).",
    )
    assignee_id: uuid.UUID | None = Field(
        default=None,
        description="Active workspace/project member user UUID assigned to execute this task.",
    )
    due_at: datetime | None = Field(
        default=None,
        description="Timezone-aware ISO-8601 deadline timestamp (normalized to UTC).",
    )
    resource_type: TaskResourceType | None = None
    resource_id: uuid.UUID | None = None

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        return _normalize_title(value)

    @field_validator("description")
    @classmethod
    def validate_description(cls, value: str | None) -> str | None:
        return _strip_optional_text(value)

    @field_validator("due_at")
    @classmethod
    def validate_due_at(cls, value: datetime | None) -> datetime | None:
        return _ensure_utc_datetime(value, field_name="due_at")

    @model_validator(mode="after")
    def validate_resource_consistency(self) -> TaskCreateRequest:
        if (self.resource_type is None) != (self.resource_id is None):
            raise ValueError("resource_type and resource_id must both be provided together.")
        if self.task_type == TaskType.ANALYTICS and self.resource_type is None:
            raise ValueError("ANALYTICS tasks require resource_type and resource_id.")
        return self


class TaskUpdateRequest(BaseModel):
    """Request payload for administrative edits to an active task."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    task_type: TaskType | None = None
    priority: TaskPriority | None = None
    due_at: datetime | None = None
    assignee_id: uuid.UUID | None = None
    resource_type: TaskResourceType | None = None
    resource_id: uuid.UUID | None = None
    expected_version: int | None = Field(
        default=None,
        ge=1,
        description="Optional optimistic concurrency version_number from last read.",
    )

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _normalize_title(value)

    @field_validator("description")
    @classmethod
    def validate_description(cls, value: str | None) -> str | None:
        return _strip_optional_text(value)

    @field_validator("due_at")
    @classmethod
    def validate_due_at(cls, value: datetime | None) -> datetime | None:
        return _ensure_utc_datetime(value, field_name="due_at")

    @model_validator(mode="after")
    def validate_resource_pair(self) -> TaskUpdateRequest:
        mutable_fields = self.model_fields_set - {"expected_version"}
        if not mutable_fields:
            raise ValueError("At least one mutable field must be provided for update.")
        if ("resource_type" in mutable_fields) != ("resource_id" in mutable_fields):
            raise ValueError("resource_type and resource_id must be updated together.")
        if (self.resource_type is None) != (self.resource_id is None):
            raise ValueError("resource_type and resource_id must either both be null or non-null.")
        return self


class TaskAssignRequest(BaseModel):
    """Assign or reassign a task to an eligible workspace/project member."""

    model_config = ConfigDict(extra="forbid")

    assignee_id: uuid.UUID | None = None
    note: str | None = Field(default=None, max_length=1000)
    expected_version: int | None = Field(default=None, ge=1)

    @field_validator("note")
    @classmethod
    def validate_note(cls, value: str | None) -> str | None:
        return _strip_optional_text(value)


class TaskPriorityUpdateRequest(BaseModel):
    """Change task priority."""

    model_config = ConfigDict(extra="forbid")

    priority: TaskPriority
    expected_version: int | None = Field(default=None, ge=1)


class TaskDeadlineUpdateRequest(BaseModel):
    """Update or clear task deadline (timezone-aware ISO-8601 datetime)."""

    model_config = ConfigDict(extra="forbid")

    due_at: datetime | None = None
    expected_version: int | None = Field(default=None, ge=1)

    @field_validator("due_at")
    @classmethod
    def validate_due_at(cls, value: datetime | None) -> datetime | None:
        return _ensure_utc_datetime(value, field_name="due_at")


class TaskProgressUpdateRequest(BaseModel):
    """Update assignee progress percentage for an IN_PROGRESS task."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "progress_percent": 65,
                "note": "Completed column type normalization checks.",
                "expected_version": 2,
            }
        },
    )

    progress_percent: int = Field(ge=0, le=100)
    note: str | None = Field(default=None, max_length=1000)
    expected_version: int | None = Field(default=None, ge=1)

    @field_validator("note")
    @classmethod
    def validate_note(cls, value: str | None) -> str | None:
        return _strip_optional_text(value)


class TaskStatusUpdateRequest(BaseModel):
    """Controlled state transition payload."""

    model_config = ConfigDict(extra="forbid")

    status: TaskStatus
    progress_percent: int | None = Field(default=None, ge=0, le=100)
    note: str | None = Field(default=None, max_length=2000)
    rejection_reason: str | None = Field(default=None, max_length=2000)
    expected_version: int | None = Field(default=None, ge=1)

    @field_validator("note", "rejection_reason")
    @classmethod
    def validate_notes(cls, value: str | None) -> str | None:
        return _strip_optional_text(value)


class TaskSubmitRequest(BaseModel):
    """Submit completed work for review."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "submission_note": "Cleaned dataset verified and profile quality checks passed.",
                "progress_percent": 100,
            }
        },
    )

    submission_note: str | None = Field(default=None, max_length=2000)
    progress_percent: int = Field(default=100, ge=0, le=100)
    expected_version: int | None = Field(default=None, ge=1)

    @field_validator("submission_note")
    @classmethod
    def validate_submission_note(cls, value: str | None) -> str | None:
        return _strip_optional_text(value)


class TaskReviewRequest(BaseModel):
    """Unified reviewer decision payload (approve or reject with mandatory reason)."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "decision": "REJECTED",
                "rejection_reason": "Missing Q4 category aggregation summary.",
                "review_note": "Re-run grouped analytics for top 5 regions.",
            }
        },
    )

    decision: Literal["APPROVED", "REJECTED"]
    review_note: str | None = Field(default=None, max_length=2000)
    rejection_reason: str | None = Field(default=None, max_length=2000)
    expected_version: int | None = Field(default=None, ge=1)

    @field_validator("review_note", "rejection_reason")
    @classmethod
    def validate_text(cls, value: str | None) -> str | None:
        return _strip_optional_text(value)

    @model_validator(mode="after")
    def validate_decision(self) -> TaskReviewRequest:
        if self.decision == "REJECTED" and (
            not self.rejection_reason or len(self.rejection_reason) < 3
        ):
            raise ValueError("rejection_reason (at least 3 characters) is required when rejecting.")
        return self


class TaskApproveRequest(BaseModel):
    """Approve submitted task work."""

    model_config = ConfigDict(extra="forbid")

    review_note: str | None = Field(default=None, max_length=2000)
    expected_version: int | None = Field(default=None, ge=1)

    @field_validator("review_note")
    @classmethod
    def validate_review_note(cls, value: str | None) -> str | None:
        return _strip_optional_text(value)


class TaskRejectRequest(BaseModel):
    """Reject submitted task work with a mandatory explanation."""

    model_config = ConfigDict(extra="forbid")

    rejection_reason: str = Field(min_length=3, max_length=2000)
    review_note: str | None = Field(default=None, max_length=2000)
    expected_version: int | None = Field(default=None, ge=1)

    @field_validator("rejection_reason")
    @classmethod
    def validate_rejection_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError("rejection_reason must contain at least 3 non-whitespace characters.")
        return cleaned

    @field_validator("review_note")
    @classmethod
    def validate_review_note(cls, value: str | None) -> str | None:
        return _strip_optional_text(value)


class TaskCancelRequest(BaseModel):
    """Cancel an active task."""

    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=1000)
    expected_version: int | None = Field(default=None, ge=1)

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str | None) -> str | None:
        return _strip_optional_text(value)


class TaskCommentCreateRequest(BaseModel):
    """Add a comment and optional progress percentage to a task."""

    model_config = ConfigDict(extra="forbid")

    body: str = Field(min_length=1, max_length=4000)
    progress_percent: int | None = Field(default=None, ge=0, le=100)

    @field_validator("body")
    @classmethod
    def validate_body(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Comment body must not be empty.")
        return cleaned


class TaskCommentUpdateRequest(BaseModel):
    """Modify an author's own task comment."""

    model_config = ConfigDict(extra="forbid")

    body: str | None = Field(default=None, min_length=1, max_length=4000)
    progress_percent: int | None = Field(default=None, ge=0, le=100)

    @field_validator("body")
    @classmethod
    def validate_body(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Comment body must not be empty.")
        return cleaned

    @model_validator(mode="after")
    def validate_non_empty_patch(self) -> TaskCommentUpdateRequest:
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided when updating a comment.")
        if "body" in self.model_fields_set and self.body is None:
            raise ValueError("Comment body cannot be null.")
        return self


class TaskResponse(BaseModel):
    """Canonical task representation with computed active/overdue state and optimistic version."""

    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID | None
    title: str
    description: str | None
    task_type: TaskType
    priority: TaskPriority
    status: TaskStatus
    progress_percent: int
    version_number: int
    is_active: bool
    is_overdue: bool
    assignee_id: uuid.UUID | None
    assignee: TaskActorSummary | None
    created_by: uuid.UUID
    creator: TaskActorSummary | None
    submitted_by: uuid.UUID | None
    submitter: TaskActorSummary | None
    reviewer_id: uuid.UUID | None
    reviewer: TaskActorSummary | None
    cancelled_by: uuid.UUID | None
    due_at: datetime | None
    started_at: datetime | None
    submitted_at: datetime | None
    submission_note: str | None
    reviewed_at: datetime | None
    review_note: str | None
    rejection_reason: str | None
    cancelled_at: datetime | None
    cancellation_reason: str | None
    resource_type: TaskResourceType | None
    resource_id: uuid.UUID | None
    resource_metadata: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class TaskListResponse(PaginatedResponse[TaskResponse]):
    """Paginated list of tasks."""


class TaskCommentResponse(BaseModel):
    """Serialized task comment entry."""

    id: uuid.UUID
    workspace_id: uuid.UUID
    task_id: uuid.UUID
    author_id: uuid.UUID
    author: TaskActorSummary | None
    body: str
    progress_percent: int | None
    edited_at: datetime | None
    created_at: datetime
    updated_at: datetime


class TaskCommentListResponse(PaginatedResponse[TaskCommentResponse]):
    """Paginated list of task comments."""


class TaskActivityEventResponse(BaseModel):
    """Serialized immutable task activity/audit event."""

    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID | None
    task_id: uuid.UUID
    sequence_number: int
    actor_id: uuid.UUID
    actor: TaskActorSummary | None
    event_type: TaskEventType
    from_status: TaskStatus | None
    to_status: TaskStatus | None
    details: dict[str, Any]
    created_at: datetime


class TaskActivityListResponse(PaginatedResponse[TaskActivityEventResponse]):
    """Paginated list of immutable task activity events."""


class TaskSummaryMetrics(BaseModel):
    """Aggregated task status, overdue, due-soon, and non-cancelled completion metrics."""

    total_tasks: int
    assigned_tasks: int
    unassigned_tasks: int
    pending_tasks: int
    in_progress_tasks: int
    submitted_tasks: int
    approved_tasks: int
    rejected_tasks: int
    cancelled_tasks: int
    active_tasks: int
    overdue_tasks: int
    due_soon_tasks: int
    due_soon_window_hours: int
    completion_percentage: float
    as_of: datetime


class WorkspaceTaskSummaryResponse(TaskSummaryMetrics):
    """Workspace-level (or member self-scoped) task summary metrics."""

    workspace_id: uuid.UUID
    project_id: uuid.UUID | None = None
    scope: Literal["workspace", "workspace_member_self", "project"]


class ProjectTaskSummaryResponse(TaskSummaryMetrics):
    """Project-level task summary metrics."""

    workspace_id: uuid.UUID
    project_id: uuid.UUID


class EmployeeWorkloadItem(BaseModel):
    """Per-employee workload breakdown within a workspace or project."""

    user_id: uuid.UUID
    email: str
    full_name: str
    user_status: UserStatus
    workspace_role: WorkspaceRole
    workspace_membership_status: MembershipStatus
    project_role: ProjectRole | None = None
    project_membership_status: MembershipStatus | None = None
    total_assigned_tasks: int
    pending_tasks: int
    in_progress_tasks: int
    submitted_tasks: int
    approved_tasks: int
    rejected_tasks: int
    cancelled_tasks: int
    active_tasks: int
    overdue_tasks: int
    due_soon_tasks: int
    completion_percentage: float


class WorkloadSummaryResponse(PaginatedResponse[EmployeeWorkloadItem]):
    """Paginated employee workload distribution paired with aggregate scope summary."""

    workspace_id: uuid.UUID
    project_id: uuid.UUID | None = None
    scope: Literal["workspace", "workspace_member_self", "project", "project_member_self"]
    summary: TaskSummaryMetrics
    due_soon_window_hours: int
    as_of: datetime
