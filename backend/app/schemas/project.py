"""Pydantic schemas for projects and project memberships."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.enums import MembershipStatus, ProjectRole, ProjectStatus, UserStatus


class ProjectCreateRequest(BaseModel):
    """Payload to create a workspace-scoped analytics project."""

    name: str = Field(min_length=2, max_length=150)
    slug: str | None = Field(default=None, min_length=2, max_length=80)
    description: str | None = Field(default=None, max_length=2000)


class ProjectUpdateRequest(BaseModel):
    """Payload to update project metadata or archive/restore status."""

    name: str | None = Field(default=None, min_length=2, max_length=150)
    description: str | None = Field(default=None, max_length=2000)
    status: ProjectStatus | None = None

    @model_validator(mode="after")
    def require_at_least_one_field(self) -> ProjectUpdateRequest:
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided for project update.")
        return self


class ProjectResponse(BaseModel):
    """Serialized project representation."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    slug: str
    description: str | None
    status: ProjectStatus
    created_by: uuid.UUID
    created_at: datetime
    updated_at: datetime


class ProjectMemberAddRequest(BaseModel):
    """Payload to assign an active workspace member to a project."""

    user_id: uuid.UUID
    role: ProjectRole = ProjectRole.VIEWER


class ProjectMemberUpdateRequest(BaseModel):
    """Payload to change a project member's role or status."""

    role: ProjectRole | None = None
    status: MembershipStatus | None = None

    @model_validator(mode="after")
    def require_at_least_one_field(self) -> ProjectMemberUpdateRequest:
        if self.role is None and self.status is None:
            raise ValueError("Either role or status must be provided.")
        return self


class ProjectMemberResponse(BaseModel):
    """Serialized project membership joined with user identity metadata."""

    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    user_id: uuid.UUID
    email: str
    full_name: str
    user_status: UserStatus
    role: ProjectRole
    status: MembershipStatus
    created_at: datetime
    updated_at: datetime
