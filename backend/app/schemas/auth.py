"""Strict Pydantic DTOs for authentication, invitations, sessions, and password recovery."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.models.enums import UserStatus, WorkspaceRole


class EmailDeliveryStatusDTO(BaseModel):
    sent: bool
    provider: str
    detail: str


class AuthStatusResponse(BaseModel):
    bootstrap_required: bool
    registration_enabled: bool
    email_verification_required: bool
    email_provider_configured: bool
    password_min_length: int


class AuthenticatedUserDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str
    status: UserStatus
    email_verified_at: datetime | None = None
    last_login_at: datetime | None = None
    created_at: datetime


class AuthSessionResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105
    expires_in: int
    session_id: uuid.UUID
    user: AuthenticatedUserDTO


class AuthMeResponse(BaseModel):
    user: AuthenticatedUserDTO
    session_id: uuid.UUID | None = None
    auth_mode: str


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str = Field(min_length=2, max_length=150)
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class RegisterResponse(BaseModel):
    account_activated: bool
    email_delivery: EmailDeliveryStatusDTO | None = None
    session: AuthSessionResponse | None = None
    user: AuthenticatedUserDTO


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class RefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    refresh_token: str | None = Field(default=None, min_length=16, max_length=256)


class ActivateAccountRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=16, max_length=256)


class InvitationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspace_id: uuid.UUID
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=150)
    workspace_role: WorkspaceRole = WorkspaceRole.MEMBER


class InvitationCreateResponse(BaseModel):
    invitation_id: uuid.UUID
    user_id: uuid.UUID
    workspace_id: uuid.UUID
    email: str
    workspace_role: WorkspaceRole
    expires_at: datetime
    email_delivery: EmailDeliveryStatusDTO


class InvitationAcceptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=16, max_length=256)
    password: str = Field(min_length=1, max_length=128)
    full_name: str | None = Field(default=None, min_length=2, max_length=150)


class PasswordResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr


class PasswordResetRequestResponse(BaseModel):
    message: str
    email_delivery: EmailDeliveryStatusDTO


class PasswordResetConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=16, max_length=256)
    new_password: str = Field(min_length=1, max_length=128)


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=128)


class AuthMessageResponse(BaseModel):
    message: str
    revoked_sessions: int = 0
