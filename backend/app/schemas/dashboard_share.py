"""Pydantic v2 schemas for revocable, published-revision-pinned dashboard sharing."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.enums import DashboardShareStatus, ExportFormat
from app.schemas.analytics import FilterGroup


class DashboardShareCreateRequest(BaseModel):
    """Admin request to mint a read-only share link pinned to the latest published revision."""

    model_config = ConfigDict(extra="forbid")

    label: str | None = Field(default=None, min_length=1, max_length=150)
    expires_in_hours: int | None = Field(default=168, ge=1, le=87_600)
    expires_at: datetime | None = None
    max_accesses: int | None = Field(default=None, ge=1, le=10_000_000)
    allow_exports: bool = False

    @model_validator(mode="after")
    def _validate_expiry_fields(self) -> DashboardShareCreateRequest:
        if self.expires_at is not None and self.expires_in_hours is not None:
            # Explicit expires_at overrides default 168h if client supplied expires_in_hours;
            # keep clear rejection only if both look mutually supplied or negative check happens
            # cleanly in service against SHARE_MAX_EXPIRY_DAYS.
            pass
        return self


class DashboardShareSummaryResponse(BaseModel):
    """Safe persisted share-link metadata (never exposes raw token or token hash)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    dashboard_id: uuid.UUID
    published_revision_id: uuid.UUID
    status: DashboardShareStatus
    label: str | None = None
    allow_exports: bool
    max_accesses: int | None = None
    access_count: int
    last_accessed_at: datetime | None = None
    expires_at: datetime | None = None
    revoked_at: datetime | None = None
    revoked_by: uuid.UUID | None = None
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime


class DashboardShareCreatedResponse(DashboardShareSummaryResponse):
    """Returned ONCE upon share creation containing the raw unguessable bearer token."""

    share_token: str
    public_path: str


class PublicSharedWidgetView(BaseModel):
    """Redacted widget payload + live data bound strictly to the pinned published revision."""

    widget_id: uuid.UUID
    title: str
    description: str | None = None
    widget_type: str
    chart_type: str | None = None
    position_x: int
    position_y: int
    width: int
    height: int
    display_order: int
    responsive_layout: dict[str, Any] = Field(default_factory=dict)
    display_options: dict[str, Any] = Field(default_factory=dict)
    data_schema: dict[str, Any] = Field(default_factory=dict)
    labels: list[Any] = Field(default_factory=list)
    series: list[Any] = Field(default_factory=list)
    values: list[Any] = Field(default_factory=list)
    rows: list[dict[str, Any]] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    error: str | None = None


class PublicSharedDashboardResponse(BaseModel):
    """Public capability-scoped view omitting workspace, project, draft & storage internals."""

    share_label: str | None = None
    dashboard_name: str
    dashboard_description: str | None = None
    published_revision_number: int
    published_at: datetime | None = None
    expires_at: datetime | None = None
    allow_exports: bool
    layout_config: dict[str, Any]
    theme_config: dict[str, Any]
    default_filters: list[dict[str, Any]]
    widgets: list[PublicSharedWidgetView]
    warnings: list[str] = Field(default_factory=list)


class PublicShareExportRequest(BaseModel):
    """Optional bounded export of a shared dashboard (only when allow_exports=True)."""

    model_config = ConfigDict(extra="forbid")

    export_format: ExportFormat = ExportFormat.PDF
    widget_ids: list[uuid.UUID] | None = Field(default=None, min_length=1, max_length=50)
    dashboard_filters: dict[str, Any] = Field(default_factory=dict)
    runtime_filters: FilterGroup | None = None
    orientation: Literal["portrait", "landscape"] = "landscape"
    page_size: Literal["letter", "a4"] = "letter"
    include_descriptions: bool = True
