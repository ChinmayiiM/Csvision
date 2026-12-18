"""Unit tests for notification idempotency, reminder windows, rollback safety, and config."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from app.core.config import Settings
from app.core.exceptions import ConflictError
from app.models.enums import (
    MembershipStatus,
    NotificationType,
    ProjectRole,
    TaskPriority,
    TaskStatus,
    TaskType,
    UserStatus,
    WorkspaceRole,
)
from app.models.notification import Notification
from app.models.project import Project
from app.models.project_membership import ProjectMembership
from app.models.task import Task
from app.models.user import User
from app.models.workspace import Workspace
from app.models.workspace_membership import WorkspaceMembership
from app.repositories.notification_repository import NotificationRepository
from app.services.permission_service import ActorIdentity
from app.services.task_reminder_service import TaskReminderService
from app.services.task_service import TaskService
from sqlalchemy import func, select
from sqlalchemy.orm import Session


def _seed_team(db_session: Session):
    owner = User(email="owner@notif.test", full_name="Owner User", status=UserStatus.ACTIVE)
    analyst = User(email="analyst@notif.test", full_name="Analyst User", status=UserStatus.ACTIVE)
    suspended = User(
        email="suspended@notif.test", full_name="Suspended User", status=UserStatus.SUSPENDED
    )
    db_session.add_all([owner, analyst, suspended])
    db_session.flush()

    ws = Workspace(name="Notif Org", slug="notif-org")
    db_session.add(ws)
    db_session.flush()

    db_session.add_all(
        [
            WorkspaceMembership(
                workspace_id=ws.id,
                user_id=owner.id,
                workspace_role=WorkspaceRole.OWNER,
                status=MembershipStatus.ACTIVE,
            ),
            WorkspaceMembership(
                workspace_id=ws.id,
                user_id=analyst.id,
                workspace_role=WorkspaceRole.MEMBER,
                status=MembershipStatus.ACTIVE,
            ),
            WorkspaceMembership(
                workspace_id=ws.id,
                user_id=suspended.id,
                workspace_role=WorkspaceRole.MEMBER,
                status=MembershipStatus.SUSPENDED,
            ),
        ]
    )
    proj = Project(
        workspace_id=ws.id,
        name="Ops Project",
        slug="ops-project",
        created_by=owner.id,
    )
    db_session.add(proj)
    db_session.flush()
    db_session.add(
        ProjectMembership(
            workspace_id=ws.id,
            project_id=proj.id,
            user_id=analyst.id,
            role=ProjectRole.EDITOR,
            status=MembershipStatus.ACTIVE,
        )
    )
    db_session.commit()
    return ws, proj, owner, analyst, suspended


def test_reminder_window_settings_parsing() -> None:
    cfg = Settings(
        APP_ENV="test",
        TASK_REMINDER_UPCOMING_WINDOWS_HOURS="2, 24, 2, 48",
    )
    assert cfg.TASK_REMINDER_UPCOMING_WINDOWS_HOURS == [48, 24, 2]


def test_notification_create_idempotency_deduplication(db_session: Session) -> None:
    ws, proj, owner, analyst, _ = _seed_team(db_session)

    first, created_1 = NotificationRepository.create_if_absent(
        db_session,
        recipient_user_id=analyst.id,
        workspace_id=ws.id,
        project_id=proj.id,
        task_id=None,
        notification_type=NotificationType.TASK_ASSIGNED,
        title="Assigned task",
        message="Assigned to you.",
        idempotency_key="dedupe-key-1",
    )
    second, created_2 = NotificationRepository.create_if_absent(
        db_session,
        recipient_user_id=analyst.id,
        workspace_id=ws.id,
        project_id=proj.id,
        task_id=None,
        notification_type=NotificationType.TASK_ASSIGNED,
        title="Assigned task duplicate",
        message="Should not duplicate.",
        idempotency_key="dedupe-key-1",
    )
    db_session.commit()

    assert created_1 is True
    assert created_2 is False
    assert first is not None and second is not None
    assert first.id == second.id

    count = db_session.scalar(
        select(func.count(Notification.id)).where(Notification.recipient_user_id == analyst.id)
    )
    assert count == 1


def test_reminder_service_upcoming_overdue_idempotency_and_terminal_exclusion(
    db_session: Session,
) -> None:
    ws, proj, owner, analyst, _ = _seed_team(db_session)
    now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)

    t_soon_24 = Task(
        workspace_id=ws.id,
        project_id=proj.id,
        title="Due in 12 hours",
        task_type=TaskType.GENERAL,
        priority=TaskPriority.HIGH,
        status=TaskStatus.IN_PROGRESS,
        assignee_id=analyst.id,
        created_by=owner.id,
        due_at=now + timedelta(hours=12),
    )
    t_soon_2 = Task(
        workspace_id=ws.id,
        project_id=proj.id,
        title="Due in 90 minutes",
        task_type=TaskType.GENERAL,
        priority=TaskPriority.URGENT,
        status=TaskStatus.PENDING,
        assignee_id=analyst.id,
        created_by=owner.id,
        due_at=now + timedelta(minutes=90),
    )
    t_overdue = Task(
        workspace_id=ws.id,
        project_id=proj.id,
        title="Past due item",
        task_type=TaskType.GENERAL,
        priority=TaskPriority.HIGH,
        status=TaskStatus.REJECTED,
        reviewer_id=owner.id,
        rejection_reason="Missing notes",
        assignee_id=analyst.id,
        created_by=owner.id,
        due_at=now - timedelta(hours=3),
    )
    t_approved = Task(
        workspace_id=ws.id,
        project_id=proj.id,
        title="Already approved past due",
        task_type=TaskType.GENERAL,
        priority=TaskPriority.MEDIUM,
        status=TaskStatus.APPROVED,
        progress_percent=100,
        reviewer_id=owner.id,
        assignee_id=analyst.id,
        created_by=owner.id,
        due_at=now - timedelta(hours=5),
    )
    t_cancelled = Task(
        workspace_id=ws.id,
        project_id=proj.id,
        title="Already cancelled past due",
        task_type=TaskType.GENERAL,
        priority=TaskPriority.LOW,
        status=TaskStatus.CANCELLED,
        assignee_id=analyst.id,
        created_by=owner.id,
        due_at=now + timedelta(hours=1),
    )
    t_unassigned = Task(
        workspace_id=ws.id,
        project_id=proj.id,
        title="Unassigned soon task",
        task_type=TaskType.GENERAL,
        priority=TaskPriority.LOW,
        status=TaskStatus.PENDING,
        assignee_id=None,
        created_by=owner.id,
        due_at=now + timedelta(hours=2),
    )
    db_session.add_all([t_soon_24, t_soon_2, t_overdue, t_approved, t_cancelled, t_unassigned])
    db_session.commit()

    first_run = TaskReminderService.run_reminder_cycle(
        db_session,
        now=now,
        upcoming_windows_hours=[24, 2],
        overdue_enabled=True,
    )
    assert first_run["upcoming_created"] == 2
    assert first_run["overdue_created"] == 1
    assert first_run["duplicates_skipped"] == 0

    # Immediate rerun for same window -> idempotent zero new notifications
    second_run = TaskReminderService.run_reminder_cycle(
        db_session,
        now=now + timedelta(minutes=15),
        upcoming_windows_hours=[24, 2],
        overdue_enabled=True,
    )
    assert second_run["upcoming_created"] == 0
    assert second_run["overdue_created"] == 0
    assert second_run["duplicates_skipped"] == 3

    # Advancing time so t_soon_24 enters the 2h window emits the tighter 2h window reminder cleanly
    later = t_soon_24.due_at - timedelta(hours=1)
    assert later is not None
    third_run = TaskReminderService.run_reminder_cycle(
        db_session,
        now=later,
        upcoming_windows_hours=[24, 2],
        overdue_enabled=False,
    )
    assert third_run["upcoming_created"] == 1

    notifs = list(
        db_session.scalars(
            select(Notification).where(Notification.recipient_user_id == analyst.id)
        ).all()
    )
    assert {n.task_id for n in notifs}.isdisjoint({t_approved.id, t_cancelled.id, t_unassigned.id})


def test_transaction_rollback_prevents_orphaned_notifications_on_task_failure(
    db_session: Session,
) -> None:
    ws, proj, owner, analyst, _ = _seed_team(db_session)
    owner_actor = ActorIdentity(
        user_id=owner.id,
        email=owner.email,
        full_name=owner.full_name,
        status=owner.status,
        auth_mode="development_fixed",
    )

    task = TaskService.create_task(
        db_session,
        owner_actor,
        workspace_id=ws.id,
        project_id=proj.id,
        title="Atomic rollback check",
        description=None,
        task_type=TaskType.GENERAL,
        priority=TaskPriority.MEDIUM,
        assignee_id=None,
        due_at=None,
        resource_type=None,
        resource_id=None,
    )
    initial_count = int(db_session.scalar(select(func.count(Notification.id))) or 0)

    # Simulate conflict when assigning with wrong version -> no partial notification may commit
    with pytest.raises(ConflictError):
        TaskService.assign_task(
            db_session,
            owner_actor,
            task.id,
            assignee_id=analyst.id,
            expected_version=99,
        )

    after_count = int(db_session.scalar(select(func.count(Notification.id))) or 0)
    assert after_count == initial_count
