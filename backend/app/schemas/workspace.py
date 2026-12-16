"""Pydantic schemas for workspaces and workspace memberships."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

from app.models.enums import MembershipStatus, UserStatus, WorkspaceRole, WorkspaceStatus


class WorkspaceCreateRequest(BaseModel):
    """Payload to create a new multi-tenant workspace."""

    name: str = Field(min_length=2, max_length=120)
    slug: str | None = Field(default=None, min_length=2, max_length=80)
    description: str | None = Field(default=None, max_length=2000)


class WorkspaceUpdateRequest(BaseModel):
    """Payload to update workspace metadata or status."""

    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    status: WorkspaceStatus | None = None

    @model_validator(mode="after")
    def require_at_least_one_field(self) -> WorkspaceUpdateRequest:
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided for workspace update.")
        return self


class WorkspaceResponse(BaseModel):
    """Serialized workspace representation."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    description: str | None
    status: WorkspaceStatus
    created_at: datetime
    updated_at: datetime


class WorkspaceMemberAddRequest(BaseModel):
    """Payload to assign an existing or newly provisioned user identity to a workspace."""

    email: EmailStr
    full_name: str | None = Field(default=None, min_length=2, max_length=150)
    workspace_role: WorkspaceRole = WorkspaceRole.MEMBER


class WorkspaceMemberUpdateRequest(BaseModel):
    """Payload to update a workspace member's role or status."""

    workspace_role: WorkspaceRole | None = None
    status: MembershipStatus | None = None

    @model_validator(mode="after")
    def require_at_least_one_field(self) -> WorkspaceMemberUpdateRequest:
        if self.workspace_role is None and self.status is None:
            raise ValueError("Either workspace_role or status must be provided.")
        return self


class WorkspaceMemberResponse(BaseModel):
    """Serialized workspace membership joined with user identity metadata."""

    id: uuid.UUID
    workspace_id: uuid.UUID
    user_id: uuid.UUID
    email: str
    full_name: str
    user_status: UserStatus
    workspace_role: WorkspaceRole
    status: MembershipStatus
    created_at: datetime
    updated_at: datetime
