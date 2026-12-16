"""Repository for workspace- and project-scoped Tasks, Comments, Events, and Workloads."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, asc, case, desc, func, or_, select, update
from sqlalchemy.orm import Session, selectinload

from app.models.enums import TaskEventType, TaskPriority, TaskStatus, TaskType
from app.models.task import Task
from app.models.task_activity_event import TaskActivityEvent
from app.models.task_comment import TaskComment

_TERMINAL_STATUS_TUPLE = (TaskStatus.APPROVED, TaskStatus.CANCELLED)


def _apply_task_scope_and_filters(
    stmt,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None = None,
    assignee_id: uuid.UUID | None = None,
    created_by: uuid.UUID | None = None,
    restrict_workspace_only_assignee_id: uuid.UUID | None = None,
    permitted_project_ids: list[uuid.UUID] | None = None,
    status: TaskStatus | None = None,
    priority: TaskPriority | None = None,
    task_type: TaskType | None = None,
    due_before: datetime | None = None,
    due_after: datetime | None = None,
    created_before: datetime | None = None,
    created_after: datetime | None = None,
    overdue_only: bool = False,
    due_soon_only: bool = False,
    active_only: bool = False,
    now_utc: datetime | None = None,
    due_soon_cutoff_utc: datetime | None = None,
    search: str | None = None,
):
    stmt = stmt.where(Task.workspace_id == workspace_id)

    if project_id is not None:
        stmt = stmt.where(Task.project_id == project_id)
    elif restrict_workspace_only_assignee_id is not None:
        # Workspace MEMBERs without workspace-wide task admin capability can view:
        # - any workspace/project task assigned directly to them
        # - any project task belonging to projects they have explicit membership in.
        if permitted_project_ids:
            stmt = stmt.where(
                or_(
                    Task.assignee_id == restrict_workspace_only_assignee_id,
                    Task.project_id.in_(permitted_project_ids),
                )
            )
        else:
            stmt = stmt.where(Task.assignee_id == restrict_workspace_only_assignee_id)

    if assignee_id is not None:
        stmt = stmt.where(Task.assignee_id == assignee_id)
    if created_by is not None:
        stmt = stmt.where(Task.created_by == created_by)
    if status is not None:
        stmt = stmt.where(Task.status == status)
    if priority is not None:
        stmt = stmt.where(Task.priority == priority)
    if task_type is not None:
        stmt = stmt.where(Task.task_type == task_type)
    if due_before is not None:
        stmt = stmt.where(Task.due_at.is_not(None), Task.due_at <= due_before)
    if due_after is not None:
        stmt = stmt.where(Task.due_at.is_not(None), Task.due_at >= due_after)
    if created_before is not None:
        stmt = stmt.where(Task.created_at <= created_before)
    if created_after is not None:
        stmt = stmt.where(Task.created_at >= created_after)
    if active_only:
        stmt = stmt.where(Task.status.notin_(_TERMINAL_STATUS_TUPLE))
    if overdue_only:
        assert now_utc is not None
        stmt = stmt.where(
            Task.due_at.is_not(None),
            Task.due_at < now_utc,
            Task.status.notin_(_TERMINAL_STATUS_TUPLE),
        )
    if due_soon_only:
        assert now_utc is not None
        assert due_soon_cutoff_utc is not None
        stmt = stmt.where(
            Task.due_at.is_not(None),
            Task.due_at >= now_utc,
            Task.due_at <= due_soon_cutoff_utc,
            Task.status.notin_(_TERMINAL_STATUS_TUPLE),
        )
    if search and search.strip():
        needle = f"%{search.strip().lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(Task.title).like(needle),
                func.lower(func.coalesce(Task.description, "")).like(needle),
            )
        )
    return stmt


def _build_aggregate_columns(*, now_utc: datetime, due_soon_cutoff_utc: datetime):
    active_cond = Task.status.notin_(_TERMINAL_STATUS_TUPLE)
    return (
        func.count(Task.id).label("total_tasks"),
        func.coalesce(func.sum(case((Task.assignee_id.is_not(None), 1), else_=0)), 0).label(
            "assigned_tasks"
        ),
        func.coalesce(func.sum(case((Task.assignee_id.is_(None), 1), else_=0)), 0).label(
            "unassigned_tasks"
        ),
        func.coalesce(func.sum(case((Task.status == TaskStatus.PENDING, 1), else_=0)), 0).label(
            "pending_tasks"
        ),
        func.coalesce(func.sum(case((Task.status == TaskStatus.IN_PROGRESS, 1), else_=0)), 0).label(
            "in_progress_tasks"
        ),
        func.coalesce(func.sum(case((Task.status == TaskStatus.SUBMITTED, 1), else_=0)), 0).label(
            "submitted_tasks"
        ),
        func.coalesce(func.sum(case((Task.status == TaskStatus.APPROVED, 1), else_=0)), 0).label(
            "approved_tasks"
        ),
        func.coalesce(func.sum(case((Task.status == TaskStatus.REJECTED, 1), else_=0)), 0).label(
            "rejected_tasks"
        ),
        func.coalesce(func.sum(case((Task.status == TaskStatus.CANCELLED, 1), else_=0)), 0).label(
            "cancelled_tasks"
        ),
        func.coalesce(
            func.sum(
                case(
                    (and_(active_cond, Task.due_at.is_not(None), Task.due_at < now_utc), 1),
                    else_=0,
                )
            ),
            0,
        ).label("overdue_tasks"),
        func.coalesce(
            func.sum(
                case(
                    (
                        and_(
                            active_cond,
                            Task.due_at.is_not(None),
                            Task.due_at >= now_utc,
                            Task.due_at <= due_soon_cutoff_utc,
                        ),
                        1,
                    ),
                    else_=0,
                )
            ),
            0,
        ).label("due_soon_tasks"),
    )


def _row_to_counts_dict(row: Any) -> dict[str, int]:
    if row is None:
        return {
            "total_tasks": 0,
            "assigned_tasks": 0,
            "unassigned_tasks": 0,
            "pending_tasks": 0,
            "in_progress_tasks": 0,
            "submitted_tasks": 0,
            "approved_tasks": 0,
            "rejected_tasks": 0,
            "cancelled_tasks": 0,
            "overdue_tasks": 0,
            "due_soon_tasks": 0,
        }
    return {
        "total_tasks": int(row.total_tasks or 0),
        "assigned_tasks": int(row.assigned_tasks or 0),
        "unassigned_tasks": int(row.unassigned_tasks or 0),
        "pending_tasks": int(row.pending_tasks or 0),
        "in_progress_tasks": int(row.in_progress_tasks or 0),
        "submitted_tasks": int(row.submitted_tasks or 0),
        "approved_tasks": int(row.approved_tasks or 0),
        "rejected_tasks": int(row.rejected_tasks or 0),
        "cancelled_tasks": int(row.cancelled_tasks or 0),
        "overdue_tasks": int(row.overdue_tasks or 0),
        "due_soon_tasks": int(row.due_soon_tasks or 0),
    }


class TaskRepository:
    """Data-access layer for Team & Task Management entities and workload aggregates."""

    @staticmethod
    def get_task_by_id(
        db: Session,
        task_id: uuid.UUID,
        *,
        for_update: bool = False,
        load_actors: bool = True,
    ) -> Task | None:
        stmt = select(Task).where(Task.id == task_id)
        if load_actors:
            stmt = stmt.options(
                selectinload(Task.assignee),
                selectinload(Task.creator),
                selectinload(Task.submitter),
                selectinload(Task.reviewer),
            )
        if for_update:
            stmt = stmt.with_for_update()
        return db.scalar(stmt)

    @staticmethod
    def compare_and_bump_version(
        db: Session,
        *,
        task_id: uuid.UUID,
        expected_version: int,
        new_version: int,
        expected_status: TaskStatus | None = None,
    ) -> int:
        """Atomically advance task version_number using DB-level compare-and-swap."""
        stmt = update(Task).where(
            Task.id == task_id,
            Task.version_number == expected_version,
        )
        if expected_status is not None:
            stmt = stmt.where(Task.status == expected_status)
        result = db.execute(
            stmt.values(version_number=new_version).execution_options(synchronize_session=False)
        )
        return int(result.rowcount or 0)

    @staticmethod
    def list_tasks(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID | None = None,
        assignee_id: uuid.UUID | None = None,
        created_by: uuid.UUID | None = None,
        restrict_workspace_only_assignee_id: uuid.UUID | None = None,
        permitted_project_ids: list[uuid.UUID] | None = None,
        status: TaskStatus | None = None,
        priority: TaskPriority | None = None,
        task_type: TaskType | None = None,
        due_before: datetime | None = None,
        due_after: datetime | None = None,
        created_before: datetime | None = None,
        created_after: datetime | None = None,
        overdue_only: bool = False,
        due_soon_only: bool = False,
        active_only: bool = False,
        now_utc: datetime | None = None,
        due_soon_cutoff_utc: datetime | None = None,
        search: str | None = None,
        sort_by: str = "created_at",
        sort_order: str = "desc",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Task], int]:
        stmt = _apply_task_scope_and_filters(
            select(Task),
            workspace_id=workspace_id,
            project_id=project_id,
            assignee_id=assignee_id,
            created_by=created_by,
            restrict_workspace_only_assignee_id=restrict_workspace_only_assignee_id,
            permitted_project_ids=permitted_project_ids,
            status=status,
            priority=priority,
            task_type=task_type,
            due_before=due_before,
            due_after=due_after,
            created_before=created_before,
            created_after=created_after,
            overdue_only=overdue_only,
            due_soon_only=due_soon_only,
            active_only=active_only,
            now_utc=now_utc,
            due_soon_cutoff_utc=due_soon_cutoff_utc,
            search=search,
        )

        total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)

        priority_rank = case(
            (Task.priority == TaskPriority.LOW, 1),
            (Task.priority == TaskPriority.MEDIUM, 2),
            (Task.priority == TaskPriority.HIGH, 3),
            (Task.priority == TaskPriority.URGENT, 4),
            else_=0,
        )
        status_rank = case(
            (Task.status == TaskStatus.PENDING, 1),
            (Task.status == TaskStatus.IN_PROGRESS, 2),
            (Task.status == TaskStatus.SUBMITTED, 3),
            (Task.status == TaskStatus.REJECTED, 4),
            (Task.status == TaskStatus.APPROVED, 5),
            (Task.status == TaskStatus.CANCELLED, 6),
            else_=0,
        )

        sort_column = {
            "title": Task.title,
            "priority": priority_rank,
            "status": status_rank,
            "progress": Task.progress_percent,
            "due_at": Task.due_at,
            "updated_at": Task.updated_at,
            "created_at": Task.created_at,
        }.get(sort_by, Task.created_at)
        order_fn = asc if sort_order == "asc" else desc

        order_clauses: list[Any] = []
        if sort_by == "due_at":
            # Ensure NULL deadlines consistently sort last across SQLite and PostgreSQL.
            order_clauses.append(asc(Task.due_at.is_(None)))
        order_clauses.append(order_fn(sort_column))
        order_clauses.append(asc(Task.id))

        items_stmt = (
            stmt.options(
                selectinload(Task.assignee),
                selectinload(Task.creator),
                selectinload(Task.submitter),
                selectinload(Task.reviewer),
            )
            .order_by(*order_clauses)
            .limit(limit)
            .offset(offset)
        )
        return list(db.scalars(items_stmt).all()), total

    @staticmethod
    def get_summary_counts(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID | None = None,
        assignee_id: uuid.UUID | None = None,
        restrict_workspace_only_assignee_id: uuid.UUID | None = None,
        permitted_project_ids: list[uuid.UUID] | None = None,
        task_type: TaskType | None = None,
        priority: TaskPriority | None = None,
        now_utc: datetime,
        due_soon_cutoff_utc: datetime,
    ) -> dict[str, int]:
        agg_cols = _build_aggregate_columns(
            now_utc=now_utc,
            due_soon_cutoff_utc=due_soon_cutoff_utc,
        )
        stmt = _apply_task_scope_and_filters(
            select(*agg_cols),
            workspace_id=workspace_id,
            project_id=project_id,
            assignee_id=assignee_id,
            restrict_workspace_only_assignee_id=restrict_workspace_only_assignee_id,
            permitted_project_ids=permitted_project_ids,
            task_type=task_type,
            priority=priority,
        )
        row = db.execute(stmt).one_or_none()
        return _row_to_counts_dict(row)

    @staticmethod
    def get_employee_workload_map(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID | None = None,
        assignee_id: uuid.UUID | None = None,
        assignee_ids: list[uuid.UUID] | None = None,
        task_type: TaskType | None = None,
        now_utc: datetime,
        due_soon_cutoff_utc: datetime,
    ) -> dict[uuid.UUID, dict[str, int]]:
        if assignee_ids is not None and not assignee_ids:
            return {}
        agg_cols = _build_aggregate_columns(
            now_utc=now_utc,
            due_soon_cutoff_utc=due_soon_cutoff_utc,
        )
        base_stmt = select(Task.assignee_id.label("assignee_id"), *agg_cols).where(
            Task.assignee_id.is_not(None)
        )
        if assignee_ids is not None:
            base_stmt = base_stmt.where(Task.assignee_id.in_(assignee_ids))

        stmt = _apply_task_scope_and_filters(
            base_stmt,
            workspace_id=workspace_id,
            project_id=project_id,
            assignee_id=assignee_id,
            task_type=task_type,
        ).group_by(Task.assignee_id)

        rows = db.execute(stmt).all()
        return {row.assignee_id: _row_to_counts_dict(row) for row in rows if row.assignee_id}

    @staticmethod
    def create_task(db: Session, task: Task) -> Task:
        db.add(task)
        db.flush()
        return task

    @staticmethod
    def get_comment_by_id(
        db: Session,
        comment_id: uuid.UUID,
        *,
        task_id: uuid.UUID | None = None,
        for_update: bool = False,
    ) -> TaskComment | None:
        stmt = select(TaskComment).where(TaskComment.id == comment_id)
        if task_id is not None:
            stmt = stmt.where(TaskComment.task_id == task_id)
        stmt = stmt.options(selectinload(TaskComment.author))
        if for_update:
            stmt = stmt.with_for_update()
        return db.scalar(stmt)

    @staticmethod
    def create_comment(db: Session, comment: TaskComment) -> TaskComment:
        if comment.created_at is None:
            now = datetime.now(UTC)
            comment.created_at = now
            comment.updated_at = now
        db.add(comment)
        db.flush()
        return comment

    @staticmethod
    def list_comments(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        task_id: uuid.UUID,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[TaskComment], int]:
        stmt = select(TaskComment).where(
            TaskComment.workspace_id == workspace_id,
            TaskComment.task_id == task_id,
        )
        total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
        items_stmt = (
            stmt.options(selectinload(TaskComment.author))
            .order_by(asc(TaskComment.created_at), asc(TaskComment.id))
            .limit(limit)
            .offset(offset)
        )
        return list(db.scalars(items_stmt).all()), total

    @staticmethod
    def add_activity_event(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID | None,
        task_id: uuid.UUID,
        actor_id: uuid.UUID,
        event_type: TaskEventType,
        from_status: TaskStatus | None = None,
        to_status: TaskStatus | None = None,
        details: dict[str, Any] | None = None,
    ) -> TaskActivityEvent:
        next_seq = (
            int(
                db.scalar(
                    select(func.coalesce(func.max(TaskActivityEvent.sequence_number), 0)).where(
                        TaskActivityEvent.task_id == task_id
                    )
                )
                or 0
            )
            + 1
        )
        event = TaskActivityEvent(
            workspace_id=workspace_id,
            project_id=project_id,
            task_id=task_id,
            sequence_number=next_seq,
            actor_id=actor_id,
            event_type=event_type,
            from_status=from_status,
            to_status=to_status,
            details=details or {},
            created_at=datetime.now(UTC),
        )
        db.add(event)
        db.flush()
        return event

    @staticmethod
    def list_activity_events(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        task_id: uuid.UUID,
        event_type: TaskEventType | None = None,
        sort_order: str = "desc",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[TaskActivityEvent], int]:
        stmt = select(TaskActivityEvent).where(
            TaskActivityEvent.workspace_id == workspace_id,
            TaskActivityEvent.task_id == task_id,
        )
        if event_type is not None:
            stmt = stmt.where(TaskActivityEvent.event_type == event_type)
        total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
        order_fn = asc if sort_order == "asc" else desc
        items_stmt = (
            stmt.options(selectinload(TaskActivityEvent.actor))
            .order_by(order_fn(TaskActivityEvent.sequence_number), order_fn(TaskActivityEvent.id))
            .limit(limit)
            .offset(offset)
        )
        return list(db.scalars(items_stmt).all()), total
