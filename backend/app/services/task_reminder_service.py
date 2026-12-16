"""Scheduled UTC task deadline reminder evaluation service (idempotent per task & window)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.enums import (
    MembershipStatus,
    NotificationType,
    ProjectStatus,
    TaskStatus,
    UserStatus,
    WorkspaceRole,
    WorkspaceStatus,
)
from app.models.project import Project
from app.models.project_membership import ProjectMembership
from app.models.task import Task
from app.models.user import User
from app.models.workspace import Workspace
from app.models.workspace_membership import WorkspaceMembership
from app.repositories.notification_repository import NotificationRepository
from app.services.task_service import as_utc, utc_now

_TERMINAL_STATUSES = (TaskStatus.APPROVED, TaskStatus.CANCELLED)


class TaskReminderService:
    """Evaluates non-terminal assigned tasks with deadlines and emits idempotent reminders."""

    @staticmethod
    def run_reminder_cycle(
        db: Session,
        *,
        now: datetime | None = None,
        upcoming_windows_hours: list[int] | None = None,
        overdue_enabled: bool | None = None,
        batch_size: int | None = None,
    ) -> dict[str, Any]:
        settings = get_settings()
        reference_now = as_utc(now) if now is not None else utc_now()
        assert reference_now is not None

        windows = sorted(
            set(
                upcoming_windows_hours
                if upcoming_windows_hours is not None
                else settings.TASK_REMINDER_UPCOMING_WINDOWS_HOURS
            )
        )
        check_overdue = (
            overdue_enabled
            if overdue_enabled is not None
            else settings.TASK_REMINDER_OVERDUE_ENABLED
        )
        chunk_limit = batch_size or settings.TASK_REMINDER_BATCH_SIZE

        if not windows and not check_overdue:
            return {
                "scanned": 0,
                "upcoming_created": 0,
                "overdue_created": 0,
                "duplicates_skipped": 0,
                "as_of": reference_now.isoformat(),
            }

        max_window = max(windows) if windows else 0
        upper_cutoff = reference_now + timedelta(hours=max_window)

        pm_join = and_(
            ProjectMembership.workspace_id == Task.workspace_id,
            ProjectMembership.project_id == Task.project_id,
            ProjectMembership.user_id == Task.assignee_id,
        )
        stmt = (
            select(Task)
            .join(Workspace, Workspace.id == Task.workspace_id)
            .join(
                WorkspaceMembership,
                and_(
                    WorkspaceMembership.workspace_id == Task.workspace_id,
                    WorkspaceMembership.user_id == Task.assignee_id,
                ),
            )
            .join(User, User.id == Task.assignee_id)
            .outerjoin(
                Project,
                and_(Project.workspace_id == Task.workspace_id, Project.id == Task.project_id),
            )
            .outerjoin(ProjectMembership, pm_join)
            .where(
                Task.status.notin_(_TERMINAL_STATUSES),
                Task.assignee_id.is_not(None),
                Task.due_at.is_not(None),
                Workspace.status == WorkspaceStatus.ACTIVE,
                WorkspaceMembership.status == MembershipStatus.ACTIVE,
                User.status == UserStatus.ACTIVE,
                or_(
                    Task.project_id.is_(None),
                    and_(
                        Project.id.is_not(None),
                        Project.status == ProjectStatus.ACTIVE,
                        or_(
                            WorkspaceMembership.workspace_role == WorkspaceRole.OWNER,
                            and_(
                                ProjectMembership.id.is_not(None),
                                ProjectMembership.status == MembershipStatus.ACTIVE,
                            ),
                        ),
                    ),
                ),
            )
        )

        if check_overdue and windows:
            stmt = stmt.where(Task.due_at <= upper_cutoff)
        elif check_overdue:
            stmt = stmt.where(Task.due_at < reference_now)
        else:
            stmt = stmt.where(Task.due_at >= reference_now, Task.due_at <= upper_cutoff)

        stmt = stmt.order_by(Task.due_at.asc(), Task.id.asc())

        scanned = 0
        upcoming_created = 0
        overdue_created = 0
        duplicates_skipped = 0

        offset = 0
        while True:
            batch = list(db.scalars(stmt.limit(chunk_limit).offset(offset)).all())
            if not batch:
                break

            for task in batch:
                scanned += 1
                due_utc = as_utc(task.due_at)
                if due_utc is None or task.assignee_id is None:
                    continue

                due_iso = due_utc.astimezone(UTC).isoformat()
                if due_utc < reference_now:
                    if not check_overdue:
                        continue
                    idempotency_key = f"reminder:task:{task.id}:due:{due_iso}:overdue"
                    _, created = NotificationRepository.create_if_absent(
                        db,
                        recipient_user_id=task.assignee_id,
                        workspace_id=task.workspace_id,
                        project_id=task.project_id,
                        task_id=task.id,
                        notification_type=NotificationType.TASK_OVERDUE,
                        title=f"Overdue task: {task.title}",
                        message=(
                            f'Task "{task.title}" passed its deadline '
                            f"({due_utc.strftime('%Y-%m-%d %H:%M UTC')})."
                        ),
                        metadata={
                            "task_id": str(task.id),
                            "task_title": task.title,
                            "due_at": due_iso,
                            "reminder_kind": "overdue",
                        },
                        idempotency_key=idempotency_key,
                        created_at=reference_now,
                    )
                    if created:
                        overdue_created += 1
                    else:
                        duplicates_skipped += 1
                else:
                    matched_window = next(
                        (w for w in windows if due_utc <= reference_now + timedelta(hours=w)),
                        None,
                    )
                    if matched_window is None:
                        continue
                    idempotency_key = (
                        f"reminder:task:{task.id}:due:{due_iso}:upcoming:{matched_window}h"
                    )
                    _, created = NotificationRepository.create_if_absent(
                        db,
                        recipient_user_id=task.assignee_id,
                        workspace_id=task.workspace_id,
                        project_id=task.project_id,
                        task_id=task.id,
                        notification_type=NotificationType.TASK_DUE_SOON,
                        title=f"Upcoming deadline ({matched_window}h window): {task.title}",
                        message=(
                            f'Task "{task.title}" is due on '
                            f"{due_utc.strftime('%Y-%m-%d %H:%M UTC')} "
                            f"(within {matched_window}h reminder window)."
                        ),
                        metadata={
                            "task_id": str(task.id),
                            "task_title": task.title,
                            "due_at": due_iso,
                            "reminder_kind": "upcoming",
                            "reminder_window_hours": matched_window,
                        },
                        idempotency_key=idempotency_key,
                        created_at=reference_now,
                    )
                    if created:
                        upcoming_created += 1
                    else:
                        duplicates_skipped += 1

            offset += len(batch)
            if len(batch) < chunk_limit:
                break

        db.commit()
        return {
            "scanned": scanned,
            "upcoming_created": upcoming_created,
            "overdue_created": overdue_created,
            "duplicates_skipped": duplicates_skipped,
            "as_of": reference_now.isoformat(),
        }
