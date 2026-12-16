"""API v1 routes for recipient-owned in-app notifications."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Body, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_actor, get_db
from app.core.exceptions import ValidationError
from app.models.enums import NotificationType
from app.models.notification import Notification
from app.schemas.common import PaginationMeta
from app.schemas.notification import (
    NotificationListResponse,
    NotificationMarkAllReadRequest,
    NotificationMarkAllReadResponse,
    NotificationResponse,
    NotificationSendRequest,
    NotificationSendResponse,
    NotificationUnreadCountResponse,
)
from app.services.notification_service import NotificationService
from app.services.permission_service import ActorIdentity
from app.services.task_service import as_utc

router = APIRouter(prefix="/notifications", tags=["Notifications"])


def _to_notification_response(item: Notification) -> NotificationResponse:
    created_at = as_utc(item.created_at)
    updated_at = as_utc(item.updated_at)
    assert created_at is not None
    assert updated_at is not None
    return NotificationResponse(
        id=item.id,
        recipient_user_id=item.recipient_user_id,
        workspace_id=item.workspace_id,
        project_id=item.project_id,
        task_id=item.task_id,
        notification_type=item.notification_type,
        title=item.title,
        message=item.message,
        is_read=bool(item.is_read),
        read_at=as_utc(item.read_at),
        metadata=item.metadata_json or {},
        created_at=created_at,
        updated_at=updated_at,
    )


@router.get(
    "",
    response_model=NotificationListResponse,
    summary="List notifications for the current actor with workspace and type filters",
)
def list_notifications(
    workspace_id: uuid.UUID | None = Query(default=None),
    notification_type: NotificationType | None = Query(default=None),
    unread_only: bool = Query(default=False),
    is_read: bool | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> NotificationListResponse:
    if unread_only and is_read is True:
        raise ValidationError("unread_only=true cannot be combined with is_read=true.")
    resolved_read_filter = False if unread_only else is_read
    items, total, unread_count = NotificationService.list_notifications(
        db,
        actor,
        workspace_id=workspace_id,
        is_read=resolved_read_filter,
        notification_type=notification_type,
        limit=limit,
        offset=offset,
    )
    return NotificationListResponse(
        items=[_to_notification_response(item) for item in items],
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
        unread_count=unread_count,
    )


@router.get(
    "/unread",
    response_model=NotificationListResponse,
    summary="List unread notifications for the current actor",
)
def list_unread_notifications(
    workspace_id: uuid.UUID | None = Query(default=None),
    notification_type: NotificationType | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> NotificationListResponse:
    items, total, unread_count = NotificationService.list_notifications(
        db,
        actor,
        workspace_id=workspace_id,
        is_read=False,
        notification_type=notification_type,
        limit=limit,
        offset=offset,
    )
    return NotificationListResponse(
        items=[_to_notification_response(item) for item in items],
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
        unread_count=unread_count,
    )


@router.get(
    "/unread-count",
    response_model=NotificationUnreadCountResponse,
    summary="Get unread notification badge count",
)
def get_unread_notification_count(
    workspace_id: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> NotificationUnreadCountResponse:
    count = NotificationService.get_unread_count(
        db,
        actor,
        workspace_id=workspace_id,
    )
    return NotificationUnreadCountResponse(unread_count=count, workspace_id=workspace_id)


@router.post(
    "/read-all",
    response_model=NotificationMarkAllReadResponse,
    summary="Mark all accessible unread notifications as read (idempotent)",
)
def mark_all_notifications_read(
    workspace_id: uuid.UUID | None = Query(default=None),
    notification_type: NotificationType | None = Query(default=None),
    payload: NotificationMarkAllReadRequest | None = Body(default=None),
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> NotificationMarkAllReadResponse:
    body_ws = payload.workspace_id if payload is not None else None
    body_type = payload.notification_type if payload is not None else None

    if workspace_id is not None and body_ws is not None and workspace_id != body_ws:
        raise ValidationError("Conflicting workspace_id between query and body.")
    if notification_type is not None and body_type is not None and notification_type != body_type:
        raise ValidationError("Conflicting notification_type between query and body.")

    resolved_ws = body_ws if body_ws is not None else workspace_id
    resolved_type = body_type if body_type is not None else notification_type

    marked_count, read_at = NotificationService.mark_all_as_read(
        db,
        actor,
        workspace_id=resolved_ws,
        notification_type=resolved_type,
    )
    return NotificationMarkAllReadResponse(
        marked_count=marked_count,
        workspace_id=resolved_ws,
        notification_type=resolved_type,
        read_at=read_at,
    )


@router.post(
    "/{notification_id}/read",
    response_model=NotificationResponse,
    summary="Mark a single owned notification as read (idempotent)",
)
def mark_notification_read(
    notification_id: uuid.UUID,
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> NotificationResponse:
    updated = NotificationService.mark_as_read(db, actor, notification_id)
    return _to_notification_response(updated)


@router.post(
    "/send",
    response_model=NotificationSendResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Send a custom in-app notification to selected workspace members",
)
def send_custom_notification(
    payload: NotificationSendRequest,
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> NotificationSendResponse:
    created = NotificationService.send_custom_notification(
        db,
        actor,
        workspace_id=payload.workspace_id,
        recipient_user_ids=payload.recipient_user_ids,
        title=payload.title,
        message=payload.message,
        project_id=payload.project_id,
        task_id=payload.task_id,
    )
    return NotificationSendResponse(
        sent_count=len(created),
        workspace_id=payload.workspace_id,
        recipient_user_ids=[item.recipient_user_id for item in created],
        notifications=[_to_notification_response(item) for item in created],
    )
