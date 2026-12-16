"""Data-access repository for persisted tenant-scoped notifications."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, desc, exists, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.models.enums import MembershipStatus, NotificationType, WorkspaceStatus
from app.models.notification import Notification
from app.models.workspace import Workspace
from app.models.workspace_membership import WorkspaceMembership


def _active_workspace_membership_clause(recipient_user_id: uuid.UUID):
    """Ensure notifications are only visible/actionable for active memberships and workspaces."""
    return exists(
        select(WorkspaceMembership.id)
        .join(Workspace, Workspace.id == WorkspaceMembership.workspace_id)
        .where(
            WorkspaceMembership.workspace_id == Notification.workspace_id,
            WorkspaceMembership.user_id == recipient_user_id,
            WorkspaceMembership.status == MembershipStatus.ACTIVE,
            Workspace.status == WorkspaceStatus.ACTIVE,
        )
    )


class NotificationRepository:
    """Repository encapsulating Notification persistence, queries, and idempotency."""

    @staticmethod
    def get_by_id(
        db: Session,
        notification_id: uuid.UUID,
        *,
        for_update: bool = False,
    ) -> Notification | None:
        stmt = select(Notification).where(Notification.id == notification_id)
        if for_update:
            stmt = stmt.with_for_update()
        return db.scalar(stmt)

    @staticmethod
    def create_if_absent(
        db: Session,
        *,
        recipient_user_id: uuid.UUID,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID | None,
        task_id: uuid.UUID | None,
        notification_type: NotificationType,
        title: str,
        message: str,
        metadata: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
        created_at: datetime | None = None,
    ) -> tuple[Notification | None, bool]:
        """Insert a notification idempotently inside the current DB transaction.

        Returns `(notification, created)` where `created=False` when deduplicated.
        """
        now = created_at or datetime.now(UTC)
        payload = metadata or {}

        if not idempotency_key:
            item = Notification(
                recipient_user_id=recipient_user_id,
                workspace_id=workspace_id,
                project_id=project_id,
                task_id=task_id,
                notification_type=notification_type,
                title=title[:200],
                message=message,
                is_read=False,
                read_at=None,
                metadata_json=payload,
                idempotency_key=None,
                created_at=now,
                updated_at=now,
            )
            db.add(item)
            db.flush()
            return item, True

        new_id = uuid.uuid4()
        dialect_name = db.get_bind().dialect.name if db.get_bind() is not None else "sqlite"
        values = {
            "id": new_id,
            "recipient_user_id": recipient_user_id,
            "workspace_id": workspace_id,
            "project_id": project_id,
            "task_id": task_id,
            "notification_type": notification_type,
            "title": title[:200],
            "message": message,
            "is_read": False,
            "read_at": None,
            "metadata_json": payload,
            "idempotency_key": idempotency_key[:180],
            "created_at": now,
            "updated_at": now,
        }

        if dialect_name == "postgresql":
            stmt = (
                pg_insert(Notification)
                .values(**values)
                .on_conflict_do_nothing(
                    index_elements=["recipient_user_id", "idempotency_key"],
                    index_where=text("idempotency_key IS NOT NULL"),
                )
            )
            result = db.execute(stmt)
        elif dialect_name == "sqlite":
            stmt = (
                sqlite_insert(Notification)
                .values(**values)
                .on_conflict_do_nothing(
                    index_elements=["recipient_user_id", "idempotency_key"],
                    index_where=text("idempotency_key IS NOT NULL"),
                )
            )
            result = db.execute(stmt)
        else:
            existing = db.scalar(
                select(Notification).where(
                    Notification.recipient_user_id == recipient_user_id,
                    Notification.idempotency_key == idempotency_key[:180],
                )
            )
            if existing is not None:
                return existing, False
            item = Notification(**values)
            db.add(item)
            db.flush()
            return item, True

        inserted = int(result.rowcount or 0) > 0
        stored = db.scalar(
            select(Notification).where(
                Notification.recipient_user_id == recipient_user_id,
                Notification.idempotency_key == idempotency_key[:180],
            )
        )
        return stored, inserted

    @staticmethod
    def list_notifications(
        db: Session,
        *,
        recipient_user_id: uuid.UUID,
        workspace_id: uuid.UUID | None = None,
        is_read: bool | None = None,
        notification_type: NotificationType | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Notification], int, int]:
        base_stmt = select(Notification).where(
            Notification.recipient_user_id == recipient_user_id,
            _active_workspace_membership_clause(recipient_user_id),
        )
        if workspace_id is not None:
            base_stmt = base_stmt.where(Notification.workspace_id == workspace_id)
        if notification_type is not None:
            base_stmt = base_stmt.where(Notification.notification_type == notification_type)

        unread_stmt = select(func.count(Notification.id)).where(
            Notification.recipient_user_id == recipient_user_id,
            Notification.is_read.is_(False),
            _active_workspace_membership_clause(recipient_user_id),
        )
        if workspace_id is not None:
            unread_stmt = unread_stmt.where(Notification.workspace_id == workspace_id)
        unread_count = int(db.scalar(unread_stmt) or 0)

        filtered_stmt = base_stmt
        if is_read is not None:
            filtered_stmt = filtered_stmt.where(Notification.is_read.is_(is_read))

        total = int(db.scalar(select(func.count()).select_from(filtered_stmt.subquery())) or 0)
        items_stmt = (
            filtered_stmt.order_by(desc(Notification.created_at), desc(Notification.id))
            .limit(limit)
            .offset(offset)
        )
        return list(db.scalars(items_stmt).all()), total, unread_count

    @staticmethod
    def get_unread_count(
        db: Session,
        *,
        recipient_user_id: uuid.UUID,
        workspace_id: uuid.UUID | None = None,
    ) -> int:
        stmt = select(func.count(Notification.id)).where(
            Notification.recipient_user_id == recipient_user_id,
            Notification.is_read.is_(False),
            _active_workspace_membership_clause(recipient_user_id),
        )
        if workspace_id is not None:
            stmt = stmt.where(Notification.workspace_id == workspace_id)
        return int(db.scalar(stmt) or 0)

    @staticmethod
    def mark_as_read(
        db: Session,
        notification: Notification,
        *,
        read_at: datetime,
    ) -> Notification:
        if not notification.is_read:
            notification.is_read = True
            notification.read_at = read_at
            notification.updated_at = read_at
            db.flush()
        return notification

    @staticmethod
    def mark_all_as_read(
        db: Session,
        *,
        recipient_user_id: uuid.UUID,
        read_at: datetime,
        workspace_id: uuid.UUID | None = None,
        notification_type: NotificationType | None = None,
    ) -> int:
        conditions = [
            Notification.recipient_user_id == recipient_user_id,
            Notification.is_read.is_(False),
            _active_workspace_membership_clause(recipient_user_id),
        ]
        if workspace_id is not None:
            conditions.append(Notification.workspace_id == workspace_id)
        if notification_type is not None:
            conditions.append(Notification.notification_type == notification_type)

        stmt = (
            update(Notification)
            .where(and_(*conditions))
            .values(is_read=True, read_at=read_at, updated_at=read_at)
            .execution_options(synchronize_session=False)
        )
        result = db.execute(stmt)
        return int(result.rowcount or 0)
