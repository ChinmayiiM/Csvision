"""API v1 routes for Team & Task Management workflows, workload analytics, comments & events."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_actor, get_db
from app.core.exceptions import ValidationError
from app.models.enums import TaskEventType, TaskPriority, TaskStatus, TaskType
from app.models.task import Task
from app.models.task_activity_event import TaskActivityEvent
from app.models.task_comment import TaskComment
from app.models.user import User
from app.schemas.common import PaginationMeta
from app.schemas.task import (
    EmployeeWorkloadItem,
    ProjectTaskSummaryResponse,
    TaskActivityEventResponse,
    TaskActivityListResponse,
    TaskActorSummary,
    TaskApproveRequest,
    TaskAssignRequest,
    TaskCancelRequest,
    TaskCommentCreateRequest,
    TaskCommentListResponse,
    TaskCommentResponse,
    TaskCommentUpdateRequest,
    TaskCreateRequest,
    TaskDeadlineUpdateRequest,
    TaskListResponse,
    TaskPriorityUpdateRequest,
    TaskProgressUpdateRequest,
    TaskRejectRequest,
    TaskResponse,
    TaskReviewRequest,
    TaskStatusUpdateRequest,
    TaskSubmitRequest,
    TaskSummaryMetrics,
    TaskUpdateRequest,
    WorkloadSummaryResponse,
    WorkspaceTaskSummaryResponse,
)
from app.services.permission_service import ActorIdentity
from app.services.task_service import (
    TaskService,
    as_utc,
    is_task_active,
    is_task_overdue,
    utc_now,
)

router = APIRouter(tags=["Tasks"])

SortField = Literal[
    "created_at",
    "updated_at",
    "due_at",
    "priority",
    "status",
    "progress",
    "title",
]


def _to_actor_summary(user: User | None) -> TaskActorSummary | None:
    if user is None:
        return None
    return TaskActorSummary(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        status=user.status,
    )


def _to_task_response(task: Task, *, now: datetime | None = None) -> TaskResponse:
    created_at = as_utc(task.created_at)
    updated_at = as_utc(task.updated_at)
    assert created_at is not None
    assert updated_at is not None
    return TaskResponse(
        id=task.id,
        workspace_id=task.workspace_id,
        project_id=task.project_id,
        title=task.title,
        description=task.description,
        task_type=task.task_type,
        priority=task.priority,
        status=task.status,
        progress_percent=task.progress_percent,
        version_number=task.version_number,
        is_active=is_task_active(task),
        is_overdue=is_task_overdue(task, now=now),
        assignee_id=task.assignee_id,
        assignee=_to_actor_summary(task.assignee),
        created_by=task.created_by,
        creator=_to_actor_summary(task.creator),
        submitted_by=task.submitted_by,
        submitter=_to_actor_summary(task.submitter),
        reviewer_id=task.reviewer_id,
        reviewer=_to_actor_summary(task.reviewer),
        cancelled_by=task.cancelled_by,
        due_at=as_utc(task.due_at),
        started_at=as_utc(task.started_at),
        submitted_at=as_utc(task.submitted_at),
        submission_note=task.submission_note,
        reviewed_at=as_utc(task.reviewed_at),
        review_note=task.review_note,
        rejection_reason=task.rejection_reason,
        cancelled_at=as_utc(task.cancelled_at),
        cancellation_reason=task.cancellation_reason,
        resource_type=task.resource_type,
        resource_id=task.resource_id,
        resource_metadata=task.resource_metadata,
        created_at=created_at,
        updated_at=updated_at,
    )


def _to_comment_response(comment: TaskComment) -> TaskCommentResponse:
    created_at = as_utc(comment.created_at)
    updated_at = as_utc(comment.updated_at)
    assert created_at is not None
    assert updated_at is not None
    return TaskCommentResponse(
        id=comment.id,
        workspace_id=comment.workspace_id,
        task_id=comment.task_id,
        author_id=comment.author_id,
        author=_to_actor_summary(comment.author),
        body=comment.body,
        progress_percent=comment.progress_percent,
        edited_at=as_utc(comment.edited_at),
        created_at=created_at,
        updated_at=updated_at,
    )


def _to_activity_response(event: TaskActivityEvent) -> TaskActivityEventResponse:
    created_at = as_utc(event.created_at)
    assert created_at is not None
    return TaskActivityEventResponse(
        id=event.id,
        workspace_id=event.workspace_id,
        project_id=event.project_id,
        task_id=event.task_id,
        sequence_number=event.sequence_number,
        actor_id=event.actor_id,
        actor=_to_actor_summary(event.actor),
        event_type=event.event_type,
        from_status=event.from_status,
        to_status=event.to_status,
        details=event.details,
        created_at=created_at,
    )


def _normalize_query_datetime(dt: datetime | None, *, field_name: str) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        raise ValidationError(f"{field_name} filter must include a timezone offset or 'Z' (UTC).")
    return as_utc(dt)


def _to_task_list_response(
    items: list[Task], total: int, limit: int, offset: int
) -> TaskListResponse:
    now = utc_now()
    return TaskListResponse(
        items=[_to_task_response(item, now=now) for item in items],
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
    )


def _to_workload_response(payload: dict, *, limit: int, offset: int) -> WorkloadSummaryResponse:
    return WorkloadSummaryResponse(
        items=[EmployeeWorkloadItem.model_validate(row) for row in payload["items"]],
        meta=PaginationMeta(total=payload["total"], limit=limit, offset=offset),
        workspace_id=payload["workspace_id"],
        project_id=payload["project_id"],
        scope=payload["scope"],
        summary=TaskSummaryMetrics.model_validate(payload["summary"]),
        due_soon_window_hours=payload["due_soon_window_hours"],
        as_of=payload["as_of"],
    )


@router.post(
    "/workspaces/{workspace_id}/tasks",
    response_model=TaskResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create task in workspace",
    description=(
        "Create a workspace-level GENERAL task or a project-scoped GENERAL/ANALYTICS task. "
        "Requires workspace owner or project ADMIN permissions."
    ),
)
def create_workspace_task(
    workspace_id: uuid.UUID,
    payload: TaskCreateRequest,
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> TaskResponse:
    task = TaskService.create_task(
        db,
        actor,
        workspace_id=workspace_id,
        project_id=payload.project_id,
        title=payload.title,
        description=payload.description,
        task_type=payload.task_type,
        priority=payload.priority,
        assignee_id=payload.assignee_id,
        due_at=payload.due_at,
        resource_type=payload.resource_type,
        resource_id=payload.resource_id,
    )
    return _to_task_response(task)


@router.get(
    "/workspaces/{workspace_id}/tasks",
    response_model=TaskListResponse,
    summary="List tasks in workspace",
    description=(
        "List tenant-isolated tasks in a workspace with assignee, creator, status, priority, "
        "type, project, deadline/creation date ranges, overdue/due-soon filtering, and stable "
        "sorting."
    ),
)
def list_workspace_tasks(
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None = None,
    assignee_id: uuid.UUID | None = None,
    created_by: uuid.UUID | None = None,
    task_status: TaskStatus | None = Query(default=None, alias="status"),
    priority: TaskPriority | None = None,
    task_type: TaskType | None = None,
    due_before: datetime | None = None,
    due_after: datetime | None = None,
    created_before: datetime | None = None,
    created_after: datetime | None = None,
    overdue_only: bool = False,
    due_soon_only: bool = False,
    due_soon_hours: int = Query(default=48, ge=1, le=720),
    active_only: bool = False,
    search: str | None = None,
    sort_by: SortField = "created_at",
    sort_order: Literal["asc", "desc"] = "desc",
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> TaskListResponse:
    items, total = TaskService.list_workspace_tasks(
        db,
        actor,
        workspace_id,
        project_id=project_id,
        assignee_id=assignee_id,
        created_by=created_by,
        status=task_status,
        priority=priority,
        task_type=task_type,
        due_before=_normalize_query_datetime(due_before, field_name="due_before"),
        due_after=_normalize_query_datetime(due_after, field_name="due_after"),
        created_before=_normalize_query_datetime(created_before, field_name="created_before"),
        created_after=_normalize_query_datetime(created_after, field_name="created_after"),
        overdue_only=overdue_only,
        due_soon_only=due_soon_only,
        due_soon_hours=due_soon_hours,
        active_only=active_only,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
        limit=limit,
        offset=offset,
    )
    return _to_task_list_response(items, total, limit, offset)


@router.get(
    "/workspaces/{workspace_id}/tasks/overdue",
    response_model=TaskListResponse,
    summary="List overdue tasks in workspace",
)
def list_workspace_overdue_tasks(
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None = None,
    assignee_id: uuid.UUID | None = None,
    created_by: uuid.UUID | None = None,
    priority: TaskPriority | None = None,
    task_type: TaskType | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> TaskListResponse:
    items, total = TaskService.list_workspace_tasks(
        db,
        actor,
        workspace_id,
        project_id=project_id,
        assignee_id=assignee_id,
        created_by=created_by,
        priority=priority,
        task_type=task_type,
        overdue_only=True,
        sort_by="due_at",
        sort_order="asc",
        limit=limit,
        offset=offset,
    )
    return _to_task_list_response(items, total, limit, offset)


@router.get(
    "/workspaces/{workspace_id}/tasks/summary",
    response_model=WorkspaceTaskSummaryResponse,
    summary="Retrieve workspace-level task summary metrics",
    description=(
        "Return status totals, active/overdue/due-soon counts, and non-cancelled completion "
        "percentage for the workspace (or a single project within it)."
    ),
)
def get_workspace_task_summary(
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None = None,
    assignee_id: uuid.UUID | None = None,
    task_type: TaskType | None = None,
    priority: TaskPriority | None = None,
    due_soon_hours: int = Query(default=48, ge=1, le=720),
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> WorkspaceTaskSummaryResponse:
    summary = TaskService.get_workspace_task_summary(
        db,
        actor,
        workspace_id,
        project_id=project_id,
        assignee_id=assignee_id,
        task_type=task_type,
        priority=priority,
        due_soon_hours=due_soon_hours,
    )
    return WorkspaceTaskSummaryResponse.model_validate(summary)


@router.get(
    "/workspaces/{workspace_id}/tasks/workload",
    response_model=WorkloadSummaryResponse,
    summary="Retrieve employee workload summaries in workspace",
    description=(
        "Return paginated employee-wise task counts, overdue/due-soon metrics, and completion "
        "percentages across a workspace. Workspace OWNER sees all members; MEMBER sees own row."
    ),
)
def get_workspace_workload(
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None = None,
    assignee_id: uuid.UUID | None = None,
    task_type: TaskType | None = None,
    due_soon_hours: int = Query(default=48, ge=1, le=720),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> WorkloadSummaryResponse:
    payload = TaskService.get_workspace_workload(
        db,
        actor,
        workspace_id,
        project_id=project_id,
        assignee_id=assignee_id,
        task_type=task_type,
        due_soon_hours=due_soon_hours,
        limit=limit,
        offset=offset,
    )
    return _to_workload_response(payload, limit=limit, offset=offset)


@router.get(
    "/workspaces/{workspace_id}/members/{user_id}/tasks",
    response_model=TaskListResponse,
    summary="List tasks assigned to a workspace member",
)
def list_workspace_member_tasks(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    task_status: TaskStatus | None = Query(default=None, alias="status"),
    priority: TaskPriority | None = None,
    task_type: TaskType | None = None,
    overdue_only: bool = False,
    due_soon_only: bool = False,
    due_soon_hours: int = Query(default=48, ge=1, le=720),
    active_only: bool = False,
    sort_by: SortField = "created_at",
    sort_order: Literal["asc", "desc"] = "desc",
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> TaskListResponse:
    items, total = TaskService.list_member_tasks_in_workspace(
        db,
        actor,
        workspace_id,
        user_id,
        status=task_status,
        priority=priority,
        task_type=task_type,
        overdue_only=overdue_only,
        due_soon_only=due_soon_only,
        due_soon_hours=due_soon_hours,
        active_only=active_only,
        sort_by=sort_by,
        sort_order=sort_order,
        limit=limit,
        offset=offset,
    )
    return _to_task_list_response(items, total, limit, offset)


@router.get(
    "/workspaces/{workspace_id}/members/{user_id}/workload",
    response_model=EmployeeWorkloadItem,
    summary="Retrieve workload metrics for a workspace member",
)
def get_workspace_member_workload(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    task_type: TaskType | None = None,
    due_soon_hours: int = Query(default=48, ge=1, le=720),
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> EmployeeWorkloadItem:
    item = TaskService.get_member_workload_in_workspace(
        db,
        actor,
        workspace_id,
        user_id,
        task_type=task_type,
        due_soon_hours=due_soon_hours,
    )
    return EmployeeWorkloadItem.model_validate(item)


@router.post(
    "/projects/{project_id}/tasks",
    response_model=TaskResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create task in project",
)
def create_project_task(
    project_id: uuid.UUID,
    payload: TaskCreateRequest,
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> TaskResponse:
    if payload.project_id is not None and payload.project_id != project_id:
        raise ValidationError("Request body project_id must match route project_id.")
    task = TaskService.create_task(
        db,
        actor,
        workspace_id=None,
        project_id=project_id,
        title=payload.title,
        description=payload.description,
        task_type=payload.task_type,
        priority=payload.priority,
        assignee_id=payload.assignee_id,
        due_at=payload.due_at,
        resource_type=payload.resource_type,
        resource_id=payload.resource_id,
    )
    return _to_task_response(task)


@router.get(
    "/projects/{project_id}/tasks",
    response_model=TaskListResponse,
    summary="List tasks in project",
)
def list_project_tasks(
    project_id: uuid.UUID,
    assignee_id: uuid.UUID | None = None,
    created_by: uuid.UUID | None = None,
    task_status: TaskStatus | None = Query(default=None, alias="status"),
    priority: TaskPriority | None = None,
    task_type: TaskType | None = None,
    due_before: datetime | None = None,
    due_after: datetime | None = None,
    created_before: datetime | None = None,
    created_after: datetime | None = None,
    overdue_only: bool = False,
    due_soon_only: bool = False,
    due_soon_hours: int = Query(default=48, ge=1, le=720),
    active_only: bool = False,
    search: str | None = None,
    sort_by: SortField = "created_at",
    sort_order: Literal["asc", "desc"] = "desc",
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> TaskListResponse:
    items, total = TaskService.list_project_tasks(
        db,
        actor,
        project_id,
        assignee_id=assignee_id,
        created_by=created_by,
        status=task_status,
        priority=priority,
        task_type=task_type,
        due_before=_normalize_query_datetime(due_before, field_name="due_before"),
        due_after=_normalize_query_datetime(due_after, field_name="due_after"),
        created_before=_normalize_query_datetime(created_before, field_name="created_before"),
        created_after=_normalize_query_datetime(created_after, field_name="created_after"),
        overdue_only=overdue_only,
        due_soon_only=due_soon_only,
        due_soon_hours=due_soon_hours,
        active_only=active_only,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
        limit=limit,
        offset=offset,
    )
    return _to_task_list_response(items, total, limit, offset)


@router.get(
    "/projects/{project_id}/tasks/overdue",
    response_model=TaskListResponse,
    summary="List overdue tasks in project",
)
def list_project_overdue_tasks(
    project_id: uuid.UUID,
    assignee_id: uuid.UUID | None = None,
    created_by: uuid.UUID | None = None,
    priority: TaskPriority | None = None,
    task_type: TaskType | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> TaskListResponse:
    items, total = TaskService.list_project_tasks(
        db,
        actor,
        project_id,
        assignee_id=assignee_id,
        created_by=created_by,
        priority=priority,
        task_type=task_type,
        overdue_only=True,
        sort_by="due_at",
        sort_order="asc",
        limit=limit,
        offset=offset,
    )
    return _to_task_list_response(items, total, limit, offset)


@router.get(
    "/projects/{project_id}/tasks/summary",
    response_model=ProjectTaskSummaryResponse,
    summary="Retrieve project-level task summary metrics",
)
def get_project_task_summary(
    project_id: uuid.UUID,
    assignee_id: uuid.UUID | None = None,
    task_type: TaskType | None = None,
    priority: TaskPriority | None = None,
    due_soon_hours: int = Query(default=48, ge=1, le=720),
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> ProjectTaskSummaryResponse:
    summary = TaskService.get_project_task_summary(
        db,
        actor,
        project_id,
        assignee_id=assignee_id,
        task_type=task_type,
        priority=priority,
        due_soon_hours=due_soon_hours,
    )
    return ProjectTaskSummaryResponse.model_validate(summary)


@router.get(
    "/projects/{project_id}/tasks/workload",
    response_model=WorkloadSummaryResponse,
    summary="Retrieve employee workload summaries in project",
)
def get_project_workload(
    project_id: uuid.UUID,
    assignee_id: uuid.UUID | None = None,
    task_type: TaskType | None = None,
    due_soon_hours: int = Query(default=48, ge=1, le=720),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> WorkloadSummaryResponse:
    payload = TaskService.get_project_workload(
        db,
        actor,
        project_id,
        assignee_id=assignee_id,
        task_type=task_type,
        due_soon_hours=due_soon_hours,
        limit=limit,
        offset=offset,
    )
    return _to_workload_response(payload, limit=limit, offset=offset)


@router.get(
    "/projects/{project_id}/members/{user_id}/tasks",
    response_model=TaskListResponse,
    summary="List tasks assigned to a project member",
)
def list_project_member_tasks(
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    task_status: TaskStatus | None = Query(default=None, alias="status"),
    priority: TaskPriority | None = None,
    task_type: TaskType | None = None,
    overdue_only: bool = False,
    due_soon_only: bool = False,
    due_soon_hours: int = Query(default=48, ge=1, le=720),
    active_only: bool = False,
    sort_by: SortField = "created_at",
    sort_order: Literal["asc", "desc"] = "desc",
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> TaskListResponse:
    items, total = TaskService.list_member_tasks_in_project(
        db,
        actor,
        project_id,
        user_id,
        status=task_status,
        priority=priority,
        task_type=task_type,
        overdue_only=overdue_only,
        due_soon_only=due_soon_only,
        due_soon_hours=due_soon_hours,
        active_only=active_only,
        sort_by=sort_by,
        sort_order=sort_order,
        limit=limit,
        offset=offset,
    )
    return _to_task_list_response(items, total, limit, offset)


@router.get(
    "/projects/{project_id}/members/{user_id}/workload",
    response_model=EmployeeWorkloadItem,
    summary="Retrieve workload metrics for a project member",
)
def get_project_member_workload(
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    task_type: TaskType | None = None,
    due_soon_hours: int = Query(default=48, ge=1, le=720),
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> EmployeeWorkloadItem:
    item = TaskService.get_member_workload_in_project(
        db,
        actor,
        project_id,
        user_id,
        task_type=task_type,
        due_soon_hours=due_soon_hours,
    )
    return EmployeeWorkloadItem.model_validate(item)


@router.get(
    "/tasks/{task_id}",
    response_model=TaskResponse,
    summary="Retrieve task details",
)
def get_task_detail(
    task_id: uuid.UUID,
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> TaskResponse:
    task = TaskService.get_task(db, actor, task_id)
    return _to_task_response(task)


@router.patch(
    "/tasks/{task_id}",
    response_model=TaskResponse,
    summary="Update task details",
)
def update_task(
    task_id: uuid.UUID,
    payload: TaskUpdateRequest,
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> TaskResponse:
    task = TaskService.update_task(
        db,
        actor,
        task_id,
        fields_set=set(payload.model_fields_set),
        title=payload.title,
        description=payload.description,
        task_type=payload.task_type,
        priority=payload.priority,
        due_at=payload.due_at,
        assignee_id=payload.assignee_id,
        resource_type=payload.resource_type,
        resource_id=payload.resource_id,
        expected_version=payload.expected_version,
    )
    return _to_task_response(task)


@router.patch(
    "/tasks/{task_id}/assign",
    response_model=TaskResponse,
    summary="Assign or reassign a task",
)
def assign_task(
    task_id: uuid.UUID,
    payload: TaskAssignRequest,
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> TaskResponse:
    task = TaskService.assign_task(
        db,
        actor,
        task_id,
        assignee_id=payload.assignee_id,
        note=payload.note,
        expected_version=payload.expected_version,
    )
    return _to_task_response(task)


@router.patch(
    "/tasks/{task_id}/priority",
    response_model=TaskResponse,
    summary="Update task priority",
)
def update_task_priority(
    task_id: uuid.UUID,
    payload: TaskPriorityUpdateRequest,
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> TaskResponse:
    task = TaskService.change_priority(
        db,
        actor,
        task_id,
        priority=payload.priority,
        expected_version=payload.expected_version,
    )
    return _to_task_response(task)


@router.patch(
    "/tasks/{task_id}/deadline",
    response_model=TaskResponse,
    summary="Update or clear task deadline",
)
def update_task_deadline(
    task_id: uuid.UUID,
    payload: TaskDeadlineUpdateRequest,
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> TaskResponse:
    task = TaskService.change_deadline(
        db,
        actor,
        task_id,
        due_at=payload.due_at,
        expected_version=payload.expected_version,
    )
    return _to_task_response(task)


@router.patch(
    "/tasks/{task_id}/progress",
    response_model=TaskResponse,
    summary="Update assignee task completion percentage",
    description=(
        "Allows the assigned active employee to update completion progress (0-100%) on an "
        "IN_PROGRESS task with optional optimistic concurrency check."
    ),
)
def update_task_progress(
    task_id: uuid.UUID,
    payload: TaskProgressUpdateRequest,
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> TaskResponse:
    task = TaskService.update_progress(
        db,
        actor,
        task_id,
        progress_percent=payload.progress_percent,
        note=payload.note,
        expected_version=payload.expected_version,
    )
    return _to_task_response(task)


@router.patch(
    "/tasks/{task_id}/status",
    response_model=TaskResponse,
    summary="Update task workflow status",
)
def update_task_status(
    task_id: uuid.UUID,
    payload: TaskStatusUpdateRequest,
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> TaskResponse:
    task = TaskService.update_status(
        db,
        actor,
        task_id,
        target_status=payload.status,
        progress_percent=payload.progress_percent,
        note=payload.note,
        rejection_reason=payload.rejection_reason,
        expected_version=payload.expected_version,
    )
    return _to_task_response(task)


@router.post(
    "/tasks/{task_id}/submit",
    response_model=TaskResponse,
    summary="Submit completed task work for review",
)
def submit_task(
    task_id: uuid.UUID,
    payload: TaskSubmitRequest,
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> TaskResponse:
    task = TaskService.submit_task(
        db,
        actor,
        task_id,
        submission_note=payload.submission_note,
        progress_percent=payload.progress_percent,
        expected_version=payload.expected_version,
    )
    return _to_task_response(task)


@router.post(
    "/tasks/{task_id}/review",
    response_model=TaskResponse,
    summary="Review a task submission (approve or reject)",
)
def review_task_submission(
    task_id: uuid.UUID,
    payload: TaskReviewRequest,
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> TaskResponse:
    if payload.decision == "APPROVED":
        task = TaskService.approve_task(
            db,
            actor,
            task_id,
            review_note=payload.review_note,
            expected_version=payload.expected_version,
        )
    else:
        assert payload.rejection_reason is not None
        task = TaskService.reject_task(
            db,
            actor,
            task_id,
            rejection_reason=payload.rejection_reason,
            review_note=payload.review_note,
            expected_version=payload.expected_version,
        )
    return _to_task_response(task)


@router.post(
    "/tasks/{task_id}/approve",
    response_model=TaskResponse,
    summary="Approve a submitted task",
)
def approve_task(
    task_id: uuid.UUID,
    payload: TaskApproveRequest,
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> TaskResponse:
    task = TaskService.approve_task(
        db,
        actor,
        task_id,
        review_note=payload.review_note,
        expected_version=payload.expected_version,
    )
    return _to_task_response(task)


@router.post(
    "/tasks/{task_id}/reject",
    response_model=TaskResponse,
    summary="Reject a submitted task with a mandatory reason",
)
def reject_task(
    task_id: uuid.UUID,
    payload: TaskRejectRequest,
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> TaskResponse:
    task = TaskService.reject_task(
        db,
        actor,
        task_id,
        rejection_reason=payload.rejection_reason,
        review_note=payload.review_note,
        expected_version=payload.expected_version,
    )
    return _to_task_response(task)


@router.post(
    "/tasks/{task_id}/cancel",
    response_model=TaskResponse,
    summary="Cancel an active task",
)
def cancel_task(
    task_id: uuid.UUID,
    payload: TaskCancelRequest,
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> TaskResponse:
    task = TaskService.cancel_task(
        db,
        actor,
        task_id,
        reason=payload.reason,
        expected_version=payload.expected_version,
    )
    return _to_task_response(task)


@router.post(
    "/tasks/{task_id}/comments",
    response_model=TaskCommentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add comment or progress update to a task",
)
def add_task_comment(
    task_id: uuid.UUID,
    payload: TaskCommentCreateRequest,
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> TaskCommentResponse:
    comment = TaskService.add_comment(
        db,
        actor,
        task_id,
        body=payload.body,
        progress_percent=payload.progress_percent,
    )
    return _to_comment_response(comment)


@router.get(
    "/tasks/{task_id}/comments",
    response_model=TaskCommentListResponse,
    summary="List task comments in chronological order",
)
def list_task_comments(
    task_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> TaskCommentListResponse:
    items, total = TaskService.list_comments(
        db,
        actor,
        task_id,
        limit=limit,
        offset=offset,
    )
    return TaskCommentListResponse(
        items=[_to_comment_response(item) for item in items],
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@router.patch(
    "/tasks/{task_id}/comments/{comment_id}",
    response_model=TaskCommentResponse,
    summary="Update own task comment",
)
def update_task_comment(
    task_id: uuid.UUID,
    comment_id: uuid.UUID,
    payload: TaskCommentUpdateRequest,
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> TaskCommentResponse:
    comment = TaskService.update_comment(
        db,
        actor,
        task_id,
        comment_id,
        fields_set=set(payload.model_fields_set),
        body=payload.body,
        progress_percent=payload.progress_percent,
    )
    return _to_comment_response(comment)


@router.get(
    "/tasks/{task_id}/activity",
    response_model=TaskActivityListResponse,
    summary="List immutable activity and audit history for a task",
)
def list_task_activity(
    task_id: uuid.UUID,
    event_type: TaskEventType | None = None,
    sort_order: Literal["asc", "desc"] = "desc",
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    actor: ActorIdentity = Depends(get_current_actor),
) -> TaskActivityListResponse:
    items, total = TaskService.list_activity_events(
        db,
        actor,
        task_id,
        event_type=event_type,
        sort_order=sort_order,
        limit=limit,
        offset=offset,
    )
    return TaskActivityListResponse(
        items=[_to_activity_response(item) for item in items],
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
    )
