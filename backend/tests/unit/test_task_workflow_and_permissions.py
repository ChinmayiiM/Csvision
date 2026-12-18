"""Unit tests for Task workflow state machine, permissions, timezone overdue, and comments."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from app.core.exceptions import ConflictError, ForbiddenError, ValidationError
from app.db.base import Base
from app.models.enums import (
    ProjectRole,
    ProjectStatus,
    TaskEventType,
    TaskPriority,
    TaskStatus,
    TaskType,
    UserStatus,
    WorkspaceRole,
)
from app.models.user import User
from app.schemas.task import TaskCreateRequest, TaskDeadlineUpdateRequest
from app.services.permission_service import ActorIdentity
from app.services.project_service import ProjectService
from app.services.task_service import TaskService, is_task_active, is_task_overdue
from app.services.workspace_service import WorkspaceService
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker


def _actor_for_user(user: User) -> ActorIdentity:
    return ActorIdentity(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        status=user.status,
        auth_mode="development_fixed",
    )


def _seed_workspace_and_project(db: Session):
    owner_user = User(
        email="owner.unit@example.com",
        full_name="Workspace Owner",
        status=UserStatus.ACTIVE,
    )
    admin_user = User(
        email="admin.unit@example.com",
        full_name="Project Admin",
        status=UserStatus.ACTIVE,
    )
    editor_user = User(
        email="editor.unit@example.com",
        full_name="Project Editor",
        status=UserStatus.ACTIVE,
    )
    viewer_user = User(
        email="viewer.unit@example.com",
        full_name="Project Viewer",
        status=UserStatus.ACTIVE,
    )
    db.add_all([owner_user, admin_user, editor_user, viewer_user])
    db.commit()

    owner_actor = _actor_for_user(owner_user)
    ws = WorkspaceService.create_workspace(
        db,
        owner_actor,
        name="Task Unit Workspace",
        description="Unit test workspace",
    )
    WorkspaceService.add_member(
        db,
        owner_actor,
        ws.id,
        email=admin_user.email,
        workspace_role=WorkspaceRole.MEMBER,
    )
    WorkspaceService.add_member(
        db,
        owner_actor,
        ws.id,
        email=editor_user.email,
        workspace_role=WorkspaceRole.MEMBER,
    )
    WorkspaceService.add_member(
        db,
        owner_actor,
        ws.id,
        email=viewer_user.email,
        workspace_role=WorkspaceRole.MEMBER,
    )
    project = ProjectService.create_project(
        db,
        owner_actor,
        ws.id,
        name="Operations Q4",
        description="Project for unit workflow tests",
    )
    ProjectService.add_member(
        db,
        owner_actor,
        project.id,
        user_id=admin_user.id,
        role=ProjectRole.ADMIN,
    )
    ProjectService.add_member(
        db,
        owner_actor,
        project.id,
        user_id=editor_user.id,
        role=ProjectRole.EDITOR,
    )
    ProjectService.add_member(
        db,
        owner_actor,
        project.id,
        user_id=viewer_user.id,
        role=ProjectRole.VIEWER,
    )
    return (
        ws,
        project,
        owner_actor,
        _actor_for_user(admin_user),
        _actor_for_user(editor_user),
        _actor_for_user(viewer_user),
    )


def test_task_schema_requires_timezone_aware_due_dates_and_normalizes_utc() -> None:
    with pytest.raises(PydanticValidationError):
        TaskCreateRequest(
            title="Missing timezone",
            due_at=datetime(2026, 12, 25, 10, 0, 0),  # naive datetime rejected
        )

    ist = timezone(timedelta(hours=5, minutes=30))
    req = TaskCreateRequest(
        title="UTC normalized task",
        due_at=datetime(2026, 12, 25, 15, 30, 0, tzinfo=ist),
    )
    assert req.due_at == datetime(2026, 12, 25, 10, 0, 0, tzinfo=UTC)

    deadline_clear = TaskDeadlineUpdateRequest(due_at=None)
    assert deadline_clear.due_at is None


def test_task_workflow_reject_rework_and_approve_with_audit_events(db_session: Session) -> None:
    ws, project, owner_actor, admin_actor, editor_actor, _ = _seed_workspace_and_project(db_session)

    task = TaskService.create_task(
        db_session,
        admin_actor,
        workspace_id=ws.id,
        project_id=project.id,
        title="Audit monthly KPI anomalies",
        description="Verify anomalies before weekly brief.",
        task_type=TaskType.GENERAL,
        priority=TaskPriority.HIGH,
        assignee_id=editor_actor.user_id,
        due_at=datetime.now(UTC) + timedelta(days=2),
        resource_type=None,
        resource_id=None,
    )
    assert task.status == TaskStatus.PENDING
    assert is_task_active(task) is True
    assert is_task_overdue(task) is False

    # Cannot skip PENDING -> SUBMITTED directly
    with pytest.raises(ValidationError):
        TaskService.submit_task(db_session, editor_actor, task.id, submission_note="Skipping start")

    # Cannot assign someone else's task progress
    with pytest.raises(ForbiddenError):
        TaskService.update_status(
            db_session,
            owner_actor,
            task.id,
            target_status=TaskStatus.IN_PROGRESS,
        )

    # Assignee starts work
    task = TaskService.update_status(
        db_session,
        editor_actor,
        task.id,
        target_status=TaskStatus.IN_PROGRESS,
        progress_percent=25,
        note="Started investigation",
    )
    assert task.status == TaskStatus.IN_PROGRESS
    assert task.started_at is not None
    assert task.progress_percent == 25

    # Assignee submits work
    task = TaskService.submit_task(
        db_session,
        editor_actor,
        task.id,
        submission_note="Initial draft ready",
        progress_percent=100,
    )
    assert task.status == TaskStatus.SUBMITTED
    assert task.submitted_by == editor_actor.user_id

    # Non-admin EDITOR cannot approve or reject another submission
    with pytest.raises(ForbiddenError):
        TaskService.approve_task(db_session, editor_actor, task.id)

    # Rejection requires mandatory reason
    with pytest.raises(ValidationError):
        TaskService.reject_task(
            db_session,
            admin_actor,
            task.id,
            rejection_reason=" ",
        )

    # Admin rejects submission with reason
    task = TaskService.reject_task(
        db_session,
        admin_actor,
        task.id,
        rejection_reason="Missing December outlier breakdown.",
        review_note="Please revisit rows above 99th percentile.",
    )
    assert task.status == TaskStatus.REJECTED
    assert task.reviewer_id == admin_actor.user_id
    assert task.rejection_reason == "Missing December outlier breakdown."
    assert is_task_active(task) is True

    # Cannot approve directly from REJECTED without rework & resubmission
    with pytest.raises(ValidationError):
        TaskService.approve_task(db_session, owner_actor, task.id)

    # Assignee cannot reassign a rejected task to its reviewer before rework
    with pytest.raises(ConflictError):
        TaskService.assign_task(
            db_session,
            owner_actor,
            task.id,
            assignee_id=admin_actor.user_id,
        )

    # Assignee re-opens work: REJECTED -> IN_PROGRESS
    task = TaskService.update_status(
        db_session,
        editor_actor,
        task.id,
        target_status=TaskStatus.IN_PROGRESS,
        progress_percent=60,
        note="Addressing reviewer feedback",
    )
    assert task.status == TaskStatus.IN_PROGRESS
    assert task.rejection_reason is None
    assert task.reviewer_id is None

    # Resubmit & approve by reviewer != assignee
    task = TaskService.submit_task(
        db_session,
        editor_actor,
        task.id,
        submission_note="Updated with outlier table",
        progress_percent=100,
    )
    task = TaskService.approve_task(
        db_session,
        owner_actor,
        task.id,
        review_note="Looks complete and accurate.",
    )
    assert task.status == TaskStatus.APPROVED
    assert task.reviewer_id == owner_actor.user_id
    assert is_task_active(task) is False
    assert is_task_overdue(task) is False

    # Approved task cannot silently transition backward or be cancelled
    with pytest.raises(ConflictError):
        TaskService.update_status(
            db_session,
            editor_actor,
            task.id,
            target_status=TaskStatus.IN_PROGRESS,
        )
    with pytest.raises(ConflictError):
        TaskService.cancel_task(db_session, owner_actor, task.id, reason="Too late")

    events, total = TaskService.list_activity_events(
        db_session,
        owner_actor,
        task.id,
        sort_order="asc",
    )
    assert total == 7
    assert [e.event_type for e in events] == [
        TaskEventType.TASK_CREATED,
        TaskEventType.TASK_STATUS_CHANGED,
        TaskEventType.TASK_SUBMITTED,
        TaskEventType.TASK_REJECTED,
        TaskEventType.TASK_STATUS_CHANGED,
        TaskEventType.TASK_SUBMITTED,
        TaskEventType.TASK_APPROVED,
    ]


def test_self_approval_blocked_and_overdue_excludes_terminal_tasks(db_session: Session) -> None:
    ws, project, owner_actor, admin_actor, editor_actor, _ = _seed_workspace_and_project(db_session)

    # Admin assigns task to themselves, works & submits it, then tries to self-approve/self-reject
    self_task = TaskService.create_task(
        db_session,
        owner_actor,
        workspace_id=ws.id,
        project_id=project.id,
        title="Self-submitted admin check",
        description=None,
        task_type=TaskType.GENERAL,
        priority=TaskPriority.URGENT,
        assignee_id=admin_actor.user_id,
        due_at=datetime.now(UTC) - timedelta(hours=3),
        resource_type=None,
        resource_id=None,
    )
    assert is_task_overdue(self_task) is True

    self_task = TaskService.update_status(
        db_session,
        admin_actor,
        self_task.id,
        target_status=TaskStatus.IN_PROGRESS,
    )
    self_task = TaskService.submit_task(
        db_session,
        admin_actor,
        self_task.id,
        submission_note="Done",
    )
    with pytest.raises(ForbiddenError):
        TaskService.approve_task(db_session, admin_actor, self_task.id)
    with pytest.raises(ForbiddenError):
        TaskService.reject_task(
            db_session,
            admin_actor,
            self_task.id,
            rejection_reason="Attempting self reject",
        )

    # Another authorized reviewer approves it -> becomes inactive and no longer overdue
    approved_task = TaskService.approve_task(
        db_session,
        owner_actor,
        self_task.id,
        review_note="Independent verification complete",
    )
    assert is_task_active(approved_task) is False
    assert is_task_overdue(approved_task) is False

    # Past-due cancelled task is also inactive and not overdue
    cancelled_task = TaskService.create_task(
        db_session,
        owner_actor,
        workspace_id=ws.id,
        project_id=project.id,
        title="Superseded task",
        description=None,
        task_type=TaskType.GENERAL,
        priority=TaskPriority.LOW,
        assignee_id=editor_actor.user_id,
        due_at=datetime.now(UTC) - timedelta(days=1),
        resource_type=None,
        resource_id=None,
    )
    assert is_task_overdue(cancelled_task) is True
    cancelled_task = TaskService.cancel_task(
        db_session,
        owner_actor,
        cancelled_task.id,
        reason="No longer needed",
    )
    assert cancelled_task.status == TaskStatus.CANCELLED
    assert is_task_active(cancelled_task) is False
    assert is_task_overdue(cancelled_task) is False


def test_comment_ownership_progress_guard_and_archived_project(db_session: Session) -> None:
    ws, project, owner_actor, admin_actor, editor_actor, viewer_actor = _seed_workspace_and_project(
        db_session
    )
    task = TaskService.create_task(
        db_session,
        admin_actor,
        workspace_id=ws.id,
        project_id=project.id,
        title="Comment isolation check",
        description=None,
        task_type=TaskType.GENERAL,
        priority=TaskPriority.MEDIUM,
        assignee_id=editor_actor.user_id,
        due_at=None,
        resource_type=None,
        resource_id=None,
    )

    # Non-assignee cannot update progress percentage via comment
    with pytest.raises(ForbiddenError):
        TaskService.add_comment(
            db_session,
            viewer_actor,
            task.id,
            body="Trying to change progress",
            progress_percent=80,
        )

    # Assignee posts comment + progress update
    c1 = TaskService.add_comment(
        db_session,
        editor_actor,
        task.id,
        body="Halfway through validation.",
        progress_percent=50,
    )
    assert c1.progress_percent == 50

    # Admin CANNOT edit employee's comment without explicit administrative policy
    with pytest.raises(ForbiddenError):
        TaskService.update_comment(
            db_session,
            admin_actor,
            task.id,
            c1.id,
            fields_set={"body"},
            body="Admin rewriting employee comment",
        )

    # Author CAN edit their own comment
    edited = TaskService.update_comment(
        db_session,
        editor_actor,
        task.id,
        c1.id,
        fields_set={"body"},
        body="Halfway through validation (revised).",
    )
    assert edited.edited_at is not None
    assert edited.body == "Halfway through validation (revised)."

    # Archiving project blocks task mutations while read inspection still works
    project.status = ProjectStatus.ARCHIVED
    db_session.commit()

    assert TaskService.get_task(db_session, viewer_actor, task.id).id == task.id
    with pytest.raises(ForbiddenError):
        TaskService.update_status(
            db_session,
            editor_actor,
            task.id,
            target_status=TaskStatus.IN_PROGRESS,
        )
    with pytest.raises(ForbiddenError):
        TaskService.assign_task(
            db_session,
            owner_actor,
            task.id,
            assignee_id=viewer_actor.user_id,
        )


def test_optimistic_locking_duplicate_guards_and_noop_event_suppression(
    db_session: Session,
) -> None:
    ws, project, owner_actor, admin_actor, editor_actor, viewer_actor = _seed_workspace_and_project(
        db_session
    )
    task = TaskService.create_task(
        db_session,
        admin_actor,
        workspace_id=ws.id,
        project_id=project.id,
        title="Concurrency and duplicate guard task",
        description=None,
        task_type=TaskType.GENERAL,
        priority=TaskPriority.MEDIUM,
        assignee_id=editor_actor.user_id,
        due_at=None,
        resource_type=None,
        resource_id=None,
    )
    assert task.version_number == 1

    # Repeat no-op assignment to same assignee succeeds without bumping version or event count.
    same_assign = TaskService.assign_task(
        db_session,
        admin_actor,
        task.id,
        assignee_id=editor_actor.user_id,
        expected_version=1,
    )
    assert same_assign.version_number == 1
    events_after_noop, total_noop = TaskService.list_activity_events(
        db_session, admin_actor, task.id
    )
    assert total_noop == 1
    assert events_after_noop[0].event_type == TaskEventType.TASK_CREATED

    # Actual reassignment bumps version to 2; stale version 1 fails with ConflictError.
    reassigned = TaskService.assign_task(
        db_session,
        admin_actor,
        task.id,
        assignee_id=viewer_actor.user_id,
        expected_version=1,
    )
    assert reassigned.version_number == 2

    with pytest.raises(ConflictError) as stale_exc:
        TaskService.change_priority(
            db_session,
            admin_actor,
            task.id,
            priority=TaskPriority.URGENT,
            expected_version=1,
        )
    assert stale_exc.value.details.get("code") == "OPTIMISTIC_LOCK_CONFLICT"

    # Assign back, start, submit, and confirm duplicate submit raises TASK_ALREADY_SUBMITTED.
    TaskService.assign_task(
        db_session,
        admin_actor,
        task.id,
        assignee_id=editor_actor.user_id,
        expected_version=2,
    )
    TaskService.update_status(
        db_session,
        editor_actor,
        task.id,
        target_status=TaskStatus.IN_PROGRESS,
        progress_percent=50,
    )
    submitted = TaskService.submit_task(db_session, editor_actor, task.id, submission_note="Ready")
    with pytest.raises(ConflictError) as dup_sub:
        TaskService.submit_task(db_session, editor_actor, submitted.id, submission_note="Again")
    assert dup_sub.value.details.get("code") == "TASK_ALREADY_SUBMITTED"

    # Reject submission and verify repeat approve/reject reports ConflictError (already reviewed).
    rejected = TaskService.reject_task(
        db_session,
        admin_actor,
        submitted.id,
        rejection_reason="Check edge counts",
    )
    with pytest.raises(ConflictError) as dup_rej:
        TaskService.reject_task(
            db_session,
            owner_actor,
            rejected.id,
            rejection_reason="Second reject",
        )
    assert dup_rej.value.details.get("code") == "TASK_ALREADY_REVIEWED"


def test_semantic_sorting_filters_and_workload_summary_calculations(
    db_session: Session,
) -> None:
    ws, project, owner_actor, admin_actor, editor_actor, viewer_actor = _seed_workspace_and_project(
        db_session
    )
    now = datetime.now(UTC)

    # Create tasks covering all statuses, priorities, deadlines (past, due_soon, future, none).
    t_overdue = TaskService.create_task(
        db_session,
        owner_actor,
        workspace_id=ws.id,
        project_id=project.id,
        title="Overdue high task",
        description=None,
        task_type=TaskType.GENERAL,
        priority=TaskPriority.HIGH,
        assignee_id=editor_actor.user_id,
        due_at=now - timedelta(hours=5),
        resource_type=None,
        resource_id=None,
    )
    t_due_soon = TaskService.create_task(
        db_session,
        admin_actor,
        workspace_id=ws.id,
        project_id=project.id,
        title="Due soon urgent task",
        description=None,
        task_type=TaskType.GENERAL,
        priority=TaskPriority.URGENT,
        assignee_id=editor_actor.user_id,
        due_at=now + timedelta(hours=12),
        resource_type=None,
        resource_id=None,
    )
    TaskService.update_status(
        db_session,
        editor_actor,
        t_due_soon.id,
        target_status=TaskStatus.IN_PROGRESS,
        progress_percent=40,
    )
    t_approved = TaskService.create_task(
        db_session,
        admin_actor,
        workspace_id=ws.id,
        project_id=project.id,
        title="Approved low task",
        description=None,
        task_type=TaskType.GENERAL,
        priority=TaskPriority.LOW,
        assignee_id=editor_actor.user_id,
        due_at=now + timedelta(days=5),
        resource_type=None,
        resource_id=None,
    )
    TaskService.update_status(
        db_session,
        editor_actor,
        t_approved.id,
        target_status=TaskStatus.IN_PROGRESS,
        progress_percent=80,
    )
    TaskService.submit_task(db_session, editor_actor, t_approved.id)
    TaskService.approve_task(db_session, owner_actor, t_approved.id)

    t_cancelled = TaskService.create_task(
        db_session,
        owner_actor,
        workspace_id=ws.id,
        project_id=project.id,
        title="Cancelled medium task",
        description=None,
        task_type=TaskType.GENERAL,
        priority=TaskPriority.MEDIUM,
        assignee_id=editor_actor.user_id,
        due_at=None,
        resource_type=None,
        resource_id=None,
    )
    TaskService.cancel_task(db_session, owner_actor, t_cancelled.id, reason="Obsolete")

    # Semantic priority sort: URGENT -> HIGH -> MEDIUM -> LOW (NOT alphabetical!)
    prio_sorted, total = TaskService.list_project_tasks(
        db_session,
        owner_actor,
        project.id,
        sort_by="priority",
        sort_order="desc",
    )
    assert total == 4
    assert [t.priority for t in prio_sorted] == [
        TaskPriority.URGENT,
        TaskPriority.HIGH,
        TaskPriority.MEDIUM,
        TaskPriority.LOW,
    ]

    # Semantic progress sort descending: 100 (approved) -> 40 (in_progress) -> 0
    prog_sorted, _ = TaskService.list_project_tasks(
        db_session,
        owner_actor,
        project.id,
        sort_by="progress",
        sort_order="desc",
    )
    assert prog_sorted[0].id == t_approved.id
    assert prog_sorted[1].id == t_due_soon.id

    # Filter by created_by and due_soon_only
    by_owner, owner_count = TaskService.list_project_tasks(
        db_session,
        owner_actor,
        project.id,
        created_by=owner_actor.user_id,
    )
    assert owner_count == 2
    assert {t.id for t in by_owner} == {t_overdue.id, t_cancelled.id}

    due_soon_items, due_soon_count = TaskService.list_project_tasks(
        db_session,
        owner_actor,
        project.id,
        due_soon_only=True,
        due_soon_hours=24,
    )
    assert due_soon_count == 1
    assert due_soon_items[0].id == t_due_soon.id

    # Reversed date range rejected cleanly
    with pytest.raises(ValidationError):
        TaskService.list_project_tasks(
            db_session,
            owner_actor,
            project.id,
            due_after=now + timedelta(days=2),
            due_before=now,
        )

    # Workload verification: editor has 4 tasks (1 approved, 1 in_progress, 1 pending, 1 cancelled)
    # Cancelled is EXCLUDED from denominator -> completion = 1 / 3 * 100 = 33.33%
    workload = TaskService.get_project_workload(
        db_session,
        owner_actor,
        project.id,
        due_soon_hours=24,
    )
    assert workload["summary"]["total_tasks"] == 4
    assert workload["summary"]["cancelled_tasks"] == 1
    assert workload["summary"]["overdue_tasks"] == 1
    assert workload["summary"]["due_soon_tasks"] == 1
    assert workload["summary"]["completion_percentage"] == pytest.approx(33.33, rel=1e-2)

    by_user = {item["user_id"]: item for item in workload["items"]}
    editor_stats = by_user[editor_actor.user_id]
    assert editor_stats["total_assigned_tasks"] == 4
    assert editor_stats["active_tasks"] == 2
    assert editor_stats["approved_tasks"] == 1
    assert editor_stats["cancelled_tasks"] == 1
    assert editor_stats["overdue_tasks"] == 1
    assert editor_stats["due_soon_tasks"] == 1
    assert editor_stats["completion_percentage"] == pytest.approx(33.33, rel=1e-2)
    assert by_user[viewer_actor.user_id]["total_assigned_tasks"] == 0


def test_concurrent_review_allows_only_one_approval(tmp_path: Path) -> None:
    db_file = tmp_path / "concurrent_tasks.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False, "timeout": 15},
    )
    Base.metadata.create_all(bind=engine)
    session_local = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    try:
        with session_local() as db:
            ws, project, owner_actor, admin_actor, editor_actor, _ = _seed_workspace_and_project(db)
            task = TaskService.create_task(
                db,
                owner_actor,
                workspace_id=ws.id,
                project_id=project.id,
                title="Concurrent approval race check",
                description=None,
                task_type=TaskType.GENERAL,
                priority=TaskPriority.HIGH,
                assignee_id=editor_actor.user_id,
                due_at=None,
                resource_type=None,
                resource_id=None,
            )
            TaskService.update_status(
                db,
                editor_actor,
                task.id,
                target_status=TaskStatus.IN_PROGRESS,
            )
            submitted = TaskService.submit_task(db, editor_actor, task.id)
            task_id = submitted.id
            submitted_version = submitted.version_number

        def _try_approve(reviewer: ActorIdentity) -> str:
            with session_local() as session:
                try:
                    TaskService.approve_task(
                        session,
                        reviewer,
                        task_id,
                        review_note="Concurrent review",
                        expected_version=submitted_version,
                    )
                    return "approved"
                except ConflictError:
                    return "conflict"

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(_try_approve, [owner_actor, admin_actor]))

        assert sorted(results) == ["approved", "conflict"]
        with session_local() as check_db:
            final_task = TaskService.get_task(check_db, owner_actor, task_id)
            assert final_task.status == TaskStatus.APPROVED
            assert final_task.version_number == submitted_version + 1
            events, total = TaskService.list_activity_events(
                check_db, owner_actor, task_id, sort_order="asc"
            )
            assert sum(1 for e in events if e.event_type == TaskEventType.TASK_APPROVED) == 1
            assert total == 4
    finally:
        engine.dispose()
