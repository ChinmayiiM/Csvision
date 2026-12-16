"""Pydantic schemas for in-app Notification inbox, read-state, and count APIs."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import NotificationType
from app.schemas.common import PaginationMeta


class NotificationResponse(BaseModel):
    """Serialized notification record returned to the authenticated recipient."""

    id: uuid.UUID
    recipient_user_id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID | None = None
    task_id: uuid.UUID | None = None
    notification_type: NotificationType
    title: str
    message: str
    is_read: bool
    read_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class NotificationListResponse(BaseModel):
    """Paginated notification feed response including unread badge counter."""

    items: list[NotificationResponse]
    meta: PaginationMeta
    unread_count: int = Field(ge=0)


class NotificationUnreadCountResponse(BaseModel):
    """Compact unread counter payload for topbar bell polling."""

    unread_count: int = Field(ge=0)
    workspace_id: uuid.UUID | None = None


class NotificationMarkAllReadRequest(BaseModel):
    """Optional filter payload for marking matching unread notifications read."""

    model_config = ConfigDict(extra="forbid")

    workspace_id: uuid.UUID | None = None
    notification_type: NotificationType | None = None


class NotificationMarkAllReadResponse(BaseModel):
    """Summary returned after bulk mark-all-read operation."""

    marked_count: int = Field(ge=0)
    workspace_id: uuid.UUID | None = None
    notification_type: NotificationType | None = None
    read_at: datetime


class NotificationSendRequest(BaseModel):
    """Payload for admins to send custom in-app notifications to workspace members."""

    model_config = ConfigDict(extra="forbid")

    workspace_id: uuid.UUID
    recipient_user_ids: list[uuid.UUID] = Field(min_length=1, max_length=100)
    title: str = Field(min_length=2, max_length=200)
    message: str = Field(min_length=1, max_length=2000)
    project_id: uuid.UUID | None = None
    task_id: uuid.UUID | None = None


class NotificationSendResponse(BaseModel):
    """Summary returned after sending custom admin notifications."""

    sent_count: int = Field(ge=0)
    workspace_id: uuid.UUID
    recipient_user_ids: list[uuid.UUID]
    notifications: list[NotificationResponse]
