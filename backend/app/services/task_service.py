"""Business logic service for Team & Task Management workflows, concurrency, and workloads."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.models.dataset_version import DatasetVersion
from app.models.enums import (
    DashboardStatus,
    DatasetStatus,
    MembershipStatus,
    ProjectStatus,
    TaskEventType,
    TaskPriority,
    TaskResourceType,
    TaskStatus,
    TaskType,
    UserStatus,
    VersionLifecycleStatus,
    WorkspaceRole,
)
from app.models.project_membership import ProjectMembership
from app.models.task import Task
from app.models.task_activity_event import TaskActivityEvent
from app.models.task_comment import TaskComment
from app.models.user import User
from app.models.workspace_membership import WorkspaceMembership
from app.repositories.dashboard_repository import DashboardRepository
from app.repositories.dataset_repository import DatasetRepository
from app.repositories.export_repository import ExportRepository
from app.repositories.project_repository import ProjectRepository
from app.repositories.task_repository import TaskRepository
from app.repositories.user_repository import UserRepository
from app.repositories.workspace_repository import WorkspaceRepository
from app.services.notification_service import NotificationService
from app.services.permission_service import (
    ActorIdentity,
    ProjectAccessContext,
    ProjectPermission,
    WorkspaceAccessContext,
    WorkspacePermission,
    evaluate_project_permission,
    require_project_permission,
    require_workspace_permission,
)
from app.services.scoping_service import resolve_project_access, resolve_workspace_access

_TERMINAL_TASK_STATUSES: frozenset[TaskStatus] = frozenset(
    {TaskStatus.APPROVED, TaskStatus.CANCELLED}
)


def utc_now() -> datetime:
    """Return timezone-aware current UTC timestamp."""
    return datetime.now(UTC)


def as_utc(dt: datetime | None) -> datetime | None:
    """Normalize persisted datetimes (naive on SQLite, tz-aware on Postgres) to UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def is_task_active(task: Task) -> bool:
    """Return True when the task is neither APPROVED nor CANCELLED."""
    return task.status not in _TERMINAL_TASK_STATUSES


def is_task_overdue(task: Task, *, now: datetime | None = None) -> bool:
    """Evaluate overdue status using timezone-aware UTC comparison on active tasks only."""
    if not is_task_active(task):
        return False
    due_utc = as_utc(task.due_at)
    if due_utc is None:
        return False
    reference_now = as_utc(now) if now is not None else utc_now()
    assert reference_now is not None
    return due_utc < reference_now


def _compute_completion_percentage(
    *,
    approved_tasks: int,
    total_tasks: int,
    cancelled_tasks: int,
) -> float:
    """Compute completion percentage while excluding cancelled tasks from the denominator."""
    eligible = total_tasks - cancelled_tasks
    if eligible <= 0:
        return 0.0
    return round((approved_tasks / eligible) * 100.0, 2)


def _validate_date_ranges(
    *,
    due_after: datetime | None = None,
    due_before: datetime | None = None,
    created_after: datetime | None = None,
    created_before: datetime | None = None,
) -> None:
    if due_after is not None and due_before is not None and due_after > due_before:
        raise ValidationError("due_after cannot be later than due_before.")
    if created_after is not None and created_before is not None and created_after > created_before:
        raise ValidationError("created_after cannot be later than created_before.")


class TaskService:
    """Tenant-isolated Team & Task Management domain service."""

    @staticmethod
    def _ensure_active_task(task: Task) -> None:
        if task.status in _TERMINAL_TASK_STATUSES:
            raise ConflictError(
                f"Task is already {task.status.value} and can no longer be modified.",
                details={"task_id": str(task.id), "status": task.status.value},
            )

    @staticmethod
    def _check_expected_version(task: Task, expected_version: int | None) -> None:
        if expected_version is not None and task.version_number != expected_version:
            raise ConflictError(
                "Task was modified concurrently; refresh to obtain the latest version_number.",
                details={
                    "code": "OPTIMISTIC_LOCK_CONFLICT",
                    "task_id": str(task.id),
                    "expected_version": expected_version,
                    "current_version": task.version_number,
                },
            )

    @staticmethod
    def _acquire_version_bump(
        db: Session,
        task: Task,
        *,
        expected_status: TaskStatus | None = None,
    ) -> int:
        prev_version = int(task.version_number)
        new_version = prev_version + 1
        try:
            rowcount = TaskRepository.compare_and_bump_version(
                db,
                task_id=task.id,
                expected_version=prev_version,
                new_version=new_version,
                expected_status=expected_status,
            )
        except (IntegrityError, OperationalError) as exc:
            db.rollback()
            raise ConflictError(
                "Task was modified concurrently; refresh to obtain the latest version_number.",
                details={"code": "OPTIMISTIC_LOCK_CONFLICT", "task_id": str(task.id)},
            ) from exc

        if rowcount != 1:
            db.rollback()
            raise ConflictError(
                "Task was modified concurrently; refresh to obtain the latest version_number.",
                details={"code": "OPTIMISTIC_LOCK_CONFLICT", "task_id": str(task.id)},
            )

        task.version_number = new_version
        return new_version

    @staticmethod
    def _commit_mutation(db: Session, task_id: uuid.UUID) -> None:
        try:
            db.commit()
        except (IntegrityError, OperationalError) as exc:
            db.rollback()
            raise ConflictError(
                "Task update conflicted with another concurrent modification.",
                details={"code": "OPTIMISTIC_LOCK_CONFLICT", "task_id": str(task_id)},
            ) from exc

    @staticmethod
    def _resolve_scope(
        db: Session,
        actor: ActorIdentity,
        *,
        workspace_id: uuid.UUID | None,
        project_id: uuid.UUID | None,
        require_manage: bool = False,
        require_active_project_for_mutation: bool = False,
    ) -> WorkspaceAccessContext | ProjectAccessContext:
        if project_id is not None:
            proj_ctx = resolve_project_access(
                db,
                actor,
                project_id,
                expected_workspace_id=workspace_id,
                permission=ProjectPermission.VIEW_PROJECT,
            )
            if require_manage:
                require_project_permission(proj_ctx, ProjectPermission.MANAGE_TASKS)
            elif (
                require_active_project_for_mutation
                and proj_ctx.project.status == ProjectStatus.ARCHIVED
            ):
                raise ForbiddenError(
                    "Project is archived; task mutations are disabled.",
                    details={"project_id": str(project_id)},
                )
            return proj_ctx

        assert workspace_id is not None
        ws_ctx = resolve_workspace_access(
            db,
            actor,
            workspace_id,
            permission=WorkspacePermission.VIEW_WORKSPACE,
        )
        if require_manage:
            require_workspace_permission(ws_ctx, WorkspacePermission.MANAGE_TASKS)
        return ws_ctx

    @staticmethod
    def _ensure_task_readable(
        db: Session,
        actor: ActorIdentity,
        task: Task,
    ) -> WorkspaceAccessContext | ProjectAccessContext:
        ctx = TaskService._resolve_scope(
            db,
            actor,
            workspace_id=task.workspace_id,
            project_id=task.project_id,
            require_manage=False,
        )
        if isinstance(ctx, WorkspaceAccessContext) and not ctx.is_workspace_owner:
            if task.assignee_id != actor.user_id:
                raise ForbiddenError(
                    "You do not have permission to access this workspace task.",
                    details={"task_id": str(task.id)},
                )
        return ctx

    @staticmethod
    def _validate_assignee(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID | None,
        assignee_id: uuid.UUID | None,
    ) -> User | None:
        if assignee_id is None:
            return None

        target_user = UserRepository.get_by_id(db, assignee_id)
        if target_user is None:
            raise NotFoundError(
                "Target assignee user was not found.",
                details={"assignee_id": str(assignee_id)},
            )
        if target_user.status != UserStatus.ACTIVE:
            raise ValidationError(
                "Cannot assign a task to an inactive or suspended user.",
                details={"assignee_id": str(assignee_id), "status": target_user.status.value},
            )

        ws_member = WorkspaceRepository.get_membership(db, workspace_id, assignee_id)
        if ws_member is None or ws_member.status != MembershipStatus.ACTIVE:
            raise ValidationError(
                "Task assignee must hold an active membership in this workspace.",
                details={"workspace_id": str(workspace_id), "assignee_id": str(assignee_id)},
            )

        if project_id is not None:
            proj_member = ProjectRepository.get_membership(
                db, workspace_id, project_id, assignee_id
            )
            if proj_member is not None:
                if proj_member.status != MembershipStatus.ACTIVE:
                    raise ValidationError(
                        "Task assignee's project membership is inactive or suspended.",
                        details={"project_id": str(project_id), "assignee_id": str(assignee_id)},
                    )
            elif ws_member.workspace_role != WorkspaceRole.OWNER:
                raise ValidationError(
                    "Task assignee must hold an active membership in this project.",
                    details={"project_id": str(project_id), "assignee_id": str(assignee_id)},
                )

        return target_user

    @staticmethod
    def _resolve_resource_binding(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID | None,
        task_type: TaskType,
        resource_type: TaskResourceType | None,
        resource_id: uuid.UUID | None,
    ) -> tuple[
        uuid.UUID | None,
        uuid.UUID | None,
        uuid.UUID | None,
        uuid.UUID | None,
        dict[str, Any],
    ]:
        if (resource_type is None) != (resource_id is None):
            raise ValidationError("resource_type and resource_id must both be provided together.")

        if task_type == TaskType.ANALYTICS and (resource_type is None or resource_id is None):
            raise ValidationError(
                "ANALYTICS tasks require both resource_type and resource_id.",
                details={"task_type": task_type.value},
            )

        if resource_type is None or resource_id is None:
            return None, None, None, None, {}

        if project_id is None:
            raise ValidationError(
                "Resource-linked tasks must belong to a project within the workspace.",
                details={"resource_type": resource_type.value},
            )

        if resource_type == TaskResourceType.DATASET:
            dataset = DatasetRepository.get_dataset_in_project(
                db,
                workspace_id=workspace_id,
                project_id=project_id,
                dataset_id=resource_id,
            )
            if dataset is None:
                raise NotFoundError(
                    "Referenced dataset was not found in this project.",
                    details={"resource_id": str(resource_id)},
                )
            if dataset.status == DatasetStatus.ARCHIVED:
                raise ConflictError(
                    "Cannot link a task to an archived dataset.",
                    details={"dataset_id": str(dataset.id)},
                )
            return (
                dataset.id,
                None,
                None,
                None,
                {
                    "resource_type": resource_type.value,
                    "resource_name": dataset.name,
                    "status": dataset.status.value,
                },
            )

        if resource_type == TaskResourceType.DATASET_VERSION:
            stmt = select(DatasetVersion).where(
                DatasetVersion.workspace_id == workspace_id,
                DatasetVersion.project_id == project_id,
                DatasetVersion.id == resource_id,
            )
            version = db.scalar(stmt)
            if version is None:
                raise NotFoundError(
                    "Referenced dataset version was not found in this project.",
                    details={"resource_id": str(resource_id)},
                )
            parent_ds = DatasetRepository.get_dataset_in_project(
                db,
                workspace_id=workspace_id,
                project_id=project_id,
                dataset_id=version.dataset_id,
            )
            if (
                parent_ds is None
                or parent_ds.status == DatasetStatus.ARCHIVED
                or version.lifecycle_status == VersionLifecycleStatus.ARCHIVED
            ):
                raise ConflictError(
                    "Cannot link a task to an archived dataset or dataset version.",
                    details={"dataset_version_id": str(version.id)},
                )
            return (
                version.dataset_id,
                version.id,
                None,
                None,
                {
                    "resource_type": resource_type.value,
                    "dataset_id": str(version.dataset_id),
                    "version_number": version.version_number,
                    "original_filename": version.original_filename,
                    "processing_status": version.processing_status.value,
                    "lifecycle_status": version.lifecycle_status.value,
                },
            )

        if resource_type == TaskResourceType.DASHBOARD:
            dashboard = DashboardRepository.get_dashboard_by_id(db, resource_id)
            if (
                dashboard is None
                or dashboard.workspace_id != workspace_id
                or dashboard.project_id != project_id
            ):
                raise NotFoundError(
                    "Referenced dashboard was not found in this project.",
                    details={"resource_id": str(resource_id)},
                )
            if dashboard.status == DashboardStatus.ARCHIVED:
                raise ConflictError(
                    "Cannot link a task to an archived dashboard.",
                    details={"dashboard_id": str(dashboard.id)},
                )
            return (
                None,
                None,
                dashboard.id,
                None,
                {
                    "resource_type": resource_type.value,
                    "resource_name": dashboard.name,
                    "status": dashboard.status.value,
                },
            )

        if resource_type == TaskResourceType.REPORT:
            export_job = ExportRepository.get_job_by_id(db, resource_id)
            if (
                export_job is None
                or export_job.workspace_id != workspace_id
                or export_job.project_id != project_id
            ):
                raise NotFoundError(
                    "Referenced report export was not found in this project.",
                    details={"resource_id": str(resource_id)},
                )
            return (
                None,
                None,
                None,
                export_job.id,
                {
                    "resource_type": resource_type.value,
                    "report_title": export_job.report_title or export_job.output_filename,
                    "export_type": export_job.export_type.value,
                    "export_format": export_job.export_format.value,
                    "status": export_job.status.value,
                },
            )

        raise ValidationError("Unsupported task resource_type.")

    @staticmethod
    def _ensure_not_self_review(task: Task, reviewer_actor: ActorIdentity) -> None:
        if (
            task.assignee_id == reviewer_actor.user_id
            or task.submitted_by == reviewer_actor.user_id
        ):
            raise ForbiddenError(
                "Users cannot review, approve, or reject their own assigned tasks or submissions.",
                details={"task_id": str(task.id)},
            )

    @staticmethod
    def _list_actor_project_ids(
        db: Session, workspace_id: uuid.UUID, user_id: uuid.UUID
    ) -> list[uuid.UUID]:
        stmt = select(ProjectMembership.project_id).where(
            ProjectMembership.workspace_id == workspace_id,
            ProjectMembership.user_id == user_id,
            ProjectMembership.status == MembershipStatus.ACTIVE,
        )
        return list(db.scalars(stmt).all())

    @staticmethod
    def create_task(
        db: Session,
        actor: ActorIdentity,
        *,
        workspace_id: uuid.UUID | None,
        project_id: uuid.UUID | None,
        title: str,
        description: str | None,
        task_type: TaskType,
        priority: TaskPriority,
        assignee_id: uuid.UUID | None,
        due_at: datetime | None,
        resource_type: TaskResourceType | None,
        resource_id: uuid.UUID | None,
    ) -> Task:
        if project_id is not None:
            proj_ctx = TaskService._resolve_scope(
                db,
                actor,
                workspace_id=workspace_id,
                project_id=project_id,
                require_manage=True,
            )
            resolved_workspace_id = proj_ctx.workspace.id
        else:
            if task_type == TaskType.ANALYTICS:
                raise ValidationError("ANALYTICS tasks must belong to a specific project.")
            ws_ctx = TaskService._resolve_scope(
                db,
                actor,
                workspace_id=workspace_id,
                project_id=None,
                require_manage=True,
            )
            resolved_workspace_id = ws_ctx.workspace.id

        TaskService._validate_assignee(
            db,
            workspace_id=resolved_workspace_id,
            project_id=project_id,
            assignee_id=assignee_id,
        )
        dataset_id, dataset_version_id, dashboard_id, export_job_id, resource_meta = (
            TaskService._resolve_resource_binding(
                db,
                workspace_id=resolved_workspace_id,
                project_id=project_id,
                task_type=task_type,
                resource_type=resource_type,
                resource_id=resource_id,
            )
        )

        task = Task(
            workspace_id=resolved_workspace_id,
            project_id=project_id,
            title=title,
            description=description,
            task_type=task_type,
            priority=priority,
            status=TaskStatus.PENDING,
            progress_percent=0,
            version_number=1,
            assignee_id=assignee_id,
            created_by=actor.user_id,
            due_at=due_at,
            resource_type=resource_type,
            resource_id=resource_id,
            dataset_id=dataset_id,
            dataset_version_id=dataset_version_id,
            dashboard_id=dashboard_id,
            export_job_id=export_job_id,
            resource_metadata=resource_meta,
        )
        TaskRepository.create_task(db, task)
        created_event = TaskRepository.add_activity_event(
            db,
            workspace_id=resolved_workspace_id,
            project_id=project_id,
            task_id=task.id,
            actor_id=actor.user_id,
            event_type=TaskEventType.TASK_CREATED,
            from_status=None,
            to_status=TaskStatus.PENDING,
            details={
                "task_type": task_type.value,
                "priority": priority.value,
                "assignee_id": str(assignee_id) if assignee_id else None,
                "due_at": due_at.isoformat() if due_at else None,
                "resource_type": resource_type.value if resource_type else None,
                "resource_id": str(resource_id) if resource_id else None,
            },
        )
        if assignee_id is not None:
            NotificationService.notify_task_assigned_or_reassigned(
                db,
                task=task,
                actor=actor,
                activity_event=created_event,
                previous_assignee_id=None,
                new_assignee_id=assignee_id,
            )
        db.commit()
        loaded = TaskRepository.get_task_by_id(db, task.id)
        assert loaded is not None
        return loaded

    @staticmethod
    def list_workspace_tasks(
        db: Session,
        actor: ActorIdentity,
        workspace_id: uuid.UUID,
        *,
        project_id: uuid.UUID | None = None,
        assignee_id: uuid.UUID | None = None,
        created_by: uuid.UUID | None = None,
        status: TaskStatus | None = None,
        priority: TaskPriority | None = None,
        task_type: TaskType | None = None,
        due_before: datetime | None = None,
        due_after: datetime | None = None,
        created_before: datetime | None = None,
        created_after: datetime | None = None,
        overdue_only: bool = False,
        due_soon_only: bool = False,
        due_soon_hours: int = 48,
        active_only: bool = False,
        search: str | None = None,
        sort_by: str = "created_at",
        sort_order: str = "desc",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Task], int]:
        _validate_date_ranges(
            due_after=due_after,
            due_before=due_before,
            created_after=created_after,
            created_before=created_before,
        )
        now = utc_now()
        due_soon_cutoff = now + timedelta(hours=due_soon_hours)
        ws_ctx = resolve_workspace_access(
            db,
            actor,
            workspace_id,
            permission=WorkspacePermission.VIEW_WORKSPACE,
        )
        if project_id is not None:
            proj_ctx = resolve_project_access(
                db,
                actor,
                project_id,
                expected_workspace_id=workspace_id,
                permission=ProjectPermission.VIEW_PROJECT,
            )
            return TaskRepository.list_tasks(
                db,
                workspace_id=proj_ctx.workspace.id,
                project_id=proj_ctx.project.id,
                assignee_id=assignee_id,
                created_by=created_by,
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
                now_utc=now,
                due_soon_cutoff_utc=due_soon_cutoff,
                search=search,
                sort_by=sort_by,
                sort_order=sort_order,
                limit=limit,
                offset=offset,
            )

        restrict_assignee: uuid.UUID | None = None
        permitted_projects: list[uuid.UUID] | None = None
        if not ws_ctx.is_workspace_owner:
            restrict_assignee = actor.user_id
            permitted_projects = TaskService._list_actor_project_ids(
                db, workspace_id, actor.user_id
            )

        return TaskRepository.list_tasks(
            db,
            workspace_id=workspace_id,
            assignee_id=assignee_id,
            created_by=created_by,
            restrict_workspace_only_assignee_id=restrict_assignee,
            permitted_project_ids=permitted_projects,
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
            now_utc=now,
            due_soon_cutoff_utc=due_soon_cutoff,
            search=search,
            sort_by=sort_by,
            sort_order=sort_order,
            limit=limit,
            offset=offset,
        )

    @staticmethod
    def list_project_tasks(
        db: Session,
        actor: ActorIdentity,
        project_id: uuid.UUID,
        *,
        assignee_id: uuid.UUID | None = None,
        created_by: uuid.UUID | None = None,
        status: TaskStatus | None = None,
        priority: TaskPriority | None = None,
        task_type: TaskType | None = None,
        due_before: datetime | None = None,
        due_after: datetime | None = None,
        created_before: datetime | None = None,
        created_after: datetime | None = None,
        overdue_only: bool = False,
        due_soon_only: bool = False,
        due_soon_hours: int = 48,
        active_only: bool = False,
        search: str | None = None,
        sort_by: str = "created_at",
        sort_order: str = "desc",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Task], int]:
        _validate_date_ranges(
            due_after=due_after,
            due_before=due_before,
            created_after=created_after,
            created_before=created_before,
        )
        now = utc_now()
        due_soon_cutoff = now + timedelta(hours=due_soon_hours)
        proj_ctx = resolve_project_access(
            db,
            actor,
            project_id,
            permission=ProjectPermission.VIEW_PROJECT,
        )
        return TaskRepository.list_tasks(
            db,
            workspace_id=proj_ctx.workspace.id,
            project_id=proj_ctx.project.id,
            assignee_id=assignee_id,
            created_by=created_by,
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
            now_utc=now,
            due_soon_cutoff_utc=due_soon_cutoff,
            search=search,
            sort_by=sort_by,
            sort_order=sort_order,
            limit=limit,
            offset=offset,
        )

    @staticmethod
    def list_member_tasks_in_workspace(
        db: Session,
        actor: ActorIdentity,
        workspace_id: uuid.UUID,
        target_user_id: uuid.UUID,
        *,
        status: TaskStatus | None = None,
        priority: TaskPriority | None = None,
        task_type: TaskType | None = None,
        overdue_only: bool = False,
        due_soon_only: bool = False,
        due_soon_hours: int = 48,
        active_only: bool = False,
        sort_by: str = "created_at",
        sort_order: str = "desc",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Task], int]:
        ws_ctx = resolve_workspace_access(
            db,
            actor,
            workspace_id,
            permission=WorkspacePermission.VIEW_WORKSPACE,
        )
        if not ws_ctx.is_workspace_owner and target_user_id != actor.user_id:
            raise ForbiddenError(
                "Only workspace owners or the member themselves may inspect member task queues.",
                details={"user_id": str(target_user_id)},
            )
        membership = WorkspaceRepository.get_membership(db, workspace_id, target_user_id)
        if membership is None:
            raise NotFoundError(
                "Workspace member not found.",
                details={"workspace_id": str(workspace_id), "user_id": str(target_user_id)},
            )

        now = utc_now()
        return TaskRepository.list_tasks(
            db,
            workspace_id=workspace_id,
            assignee_id=target_user_id,
            status=status,
            priority=priority,
            task_type=task_type,
            overdue_only=overdue_only,
            due_soon_only=due_soon_only,
            active_only=active_only,
            now_utc=now,
            due_soon_cutoff_utc=now + timedelta(hours=due_soon_hours),
            sort_by=sort_by,
            sort_order=sort_order,
            limit=limit,
            offset=offset,
        )

    @staticmethod
    def list_member_tasks_in_project(
        db: Session,
        actor: ActorIdentity,
        project_id: uuid.UUID,
        target_user_id: uuid.UUID,
        *,
        status: TaskStatus | None = None,
        priority: TaskPriority | None = None,
        task_type: TaskType | None = None,
        overdue_only: bool = False,
        due_soon_only: bool = False,
        due_soon_hours: int = 48,
        active_only: bool = False,
        sort_by: str = "created_at",
        sort_order: str = "desc",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Task], int]:
        proj_ctx = resolve_project_access(
            db,
            actor,
            project_id,
            permission=ProjectPermission.VIEW_PROJECT,
        )
        is_manager = evaluate_project_permission(proj_ctx, ProjectPermission.MANAGE_TASKS).allowed
        if not is_manager and target_user_id != actor.user_id:
            raise ForbiddenError(
                "Only project administrators or the member themselves may query member task queues.",  # noqa: E501
                details={"project_id": str(project_id), "user_id": str(target_user_id)},
            )

        ws_member = WorkspaceRepository.get_membership(db, proj_ctx.workspace.id, target_user_id)
        proj_member = ProjectRepository.get_membership(
            db, proj_ctx.workspace.id, proj_ctx.project.id, target_user_id
        )
        is_ws_owner = ws_member is not None and ws_member.workspace_role == WorkspaceRole.OWNER
        if proj_member is None and not is_ws_owner:
            raise NotFoundError(
                "Project member not found.",
                details={"project_id": str(project_id), "user_id": str(target_user_id)},
            )

        now = utc_now()
        return TaskRepository.list_tasks(
            db,
            workspace_id=proj_ctx.workspace.id,
            project_id=proj_ctx.project.id,
            assignee_id=target_user_id,
            status=status,
            priority=priority,
            task_type=task_type,
            overdue_only=overdue_only,
            due_soon_only=due_soon_only,
            active_only=active_only,
            now_utc=now,
            due_soon_cutoff_utc=now + timedelta(hours=due_soon_hours),
            sort_by=sort_by,
            sort_order=sort_order,
            limit=limit,
            offset=offset,
        )

    @staticmethod
    def _build_summary_dict(
        counts: dict[str, int],
        *,
        due_soon_hours: int,
        as_of: datetime,
    ) -> dict[str, Any]:
        total = counts["total_tasks"]
        approved = counts["approved_tasks"]
        cancelled = counts["cancelled_tasks"]
        active = total - approved - cancelled
        return {
            **counts,
            "active_tasks": active,
            "due_soon_window_hours": due_soon_hours,
            "completion_percentage": _compute_completion_percentage(
                approved_tasks=approved,
                total_tasks=total,
                cancelled_tasks=cancelled,
            ),
            "as_of": as_of,
        }

    @staticmethod
    def _build_workload_item(
        *,
        user: User,
        ws_membership: WorkspaceMembership,
        proj_membership: ProjectMembership | None,
        counts: dict[str, int],
    ) -> dict[str, Any]:
        total = counts["total_tasks"]
        approved = counts["approved_tasks"]
        cancelled = counts["cancelled_tasks"]
        return {
            "user_id": user.id,
            "email": user.email,
            "full_name": user.full_name,
            "user_status": user.status,
            "workspace_role": ws_membership.workspace_role,
            "workspace_membership_status": ws_membership.status,
            "project_role": proj_membership.role if proj_membership is not None else None,
            "project_membership_status": (
                proj_membership.status if proj_membership is not None else None
            ),
            "total_assigned_tasks": total,
            "pending_tasks": counts["pending_tasks"],
            "in_progress_tasks": counts["in_progress_tasks"],
            "submitted_tasks": counts["submitted_tasks"],
            "approved_tasks": approved,
            "rejected_tasks": counts["rejected_tasks"],
            "cancelled_tasks": cancelled,
            "active_tasks": total - approved - cancelled,
            "overdue_tasks": counts["overdue_tasks"],
            "due_soon_tasks": counts["due_soon_tasks"],
            "completion_percentage": _compute_completion_percentage(
                approved_tasks=approved,
                total_tasks=total,
                cancelled_tasks=cancelled,
            ),
        }

    @staticmethod
    def get_workspace_task_summary(
        db: Session,
        actor: ActorIdentity,
        workspace_id: uuid.UUID,
        *,
        project_id: uuid.UUID | None = None,
        assignee_id: uuid.UUID | None = None,
        task_type: TaskType | None = None,
        priority: TaskPriority | None = None,
        due_soon_hours: int = 48,
    ) -> dict[str, Any]:
        now = utc_now()
        due_soon_cutoff = now + timedelta(hours=due_soon_hours)
        ws_ctx = resolve_workspace_access(
            db,
            actor,
            workspace_id,
            permission=WorkspacePermission.VIEW_WORKSPACE,
        )

        if project_id is not None:
            proj_ctx = resolve_project_access(
                db,
                actor,
                project_id,
                expected_workspace_id=workspace_id,
                permission=ProjectPermission.VIEW_PROJECT,
            )
            is_manager = evaluate_project_permission(
                proj_ctx, ProjectPermission.MANAGE_TASKS
            ).allowed
            if not is_manager and assignee_id is not None and assignee_id != actor.user_id:
                raise ForbiddenError(
                    "Only project administrators may inspect another member's task summary.",
                    details={"project_id": str(project_id), "assignee_id": str(assignee_id)},
                )
            counts = TaskRepository.get_summary_counts(
                db,
                workspace_id=proj_ctx.workspace.id,
                project_id=proj_ctx.project.id,
                assignee_id=assignee_id,
                task_type=task_type,
                priority=priority,
                now_utc=now,
                due_soon_cutoff_utc=due_soon_cutoff,
            )
            return {
                "workspace_id": proj_ctx.workspace.id,
                "project_id": proj_ctx.project.id,
                "scope": "project",
                **TaskService._build_summary_dict(counts, due_soon_hours=due_soon_hours, as_of=now),
            }

        restrict_assignee: uuid.UUID | None = None
        permitted_projects: list[uuid.UUID] | None = None
        scope = "workspace"
        if not ws_ctx.is_workspace_owner:
            if assignee_id is not None and assignee_id != actor.user_id:
                raise ForbiddenError(
                    "Only workspace owners may inspect another member's workspace summary.",
                    details={"workspace_id": str(workspace_id), "assignee_id": str(assignee_id)},
                )
            restrict_assignee = actor.user_id
            permitted_projects = TaskService._list_actor_project_ids(
                db, workspace_id, actor.user_id
            )
            scope = "workspace_member_self"

        counts = TaskRepository.get_summary_counts(
            db,
            workspace_id=workspace_id,
            assignee_id=assignee_id,
            restrict_workspace_only_assignee_id=restrict_assignee,
            permitted_project_ids=permitted_projects,
            task_type=task_type,
            priority=priority,
            now_utc=now,
            due_soon_cutoff_utc=due_soon_cutoff,
        )
        return {
            "workspace_id": workspace_id,
            "project_id": None,
            "scope": scope,
            **TaskService._build_summary_dict(counts, due_soon_hours=due_soon_hours, as_of=now),
        }

    @staticmethod
    def get_project_task_summary(
        db: Session,
        actor: ActorIdentity,
        project_id: uuid.UUID,
        *,
        assignee_id: uuid.UUID | None = None,
        task_type: TaskType | None = None,
        priority: TaskPriority | None = None,
        due_soon_hours: int = 48,
    ) -> dict[str, Any]:
        now = utc_now()
        due_soon_cutoff = now + timedelta(hours=due_soon_hours)
        proj_ctx = resolve_project_access(
            db,
            actor,
            project_id,
            permission=ProjectPermission.VIEW_PROJECT,
        )
        is_manager = evaluate_project_permission(proj_ctx, ProjectPermission.MANAGE_TASKS).allowed
        if not is_manager and assignee_id is not None and assignee_id != actor.user_id:
            raise ForbiddenError(
                "Only project administrators may inspect another member's task summary.",
                details={"project_id": str(project_id), "assignee_id": str(assignee_id)},
            )
        counts = TaskRepository.get_summary_counts(
            db,
            workspace_id=proj_ctx.workspace.id,
            project_id=proj_ctx.project.id,
            assignee_id=assignee_id,
            task_type=task_type,
            priority=priority,
            now_utc=now,
            due_soon_cutoff_utc=due_soon_cutoff,
        )
        return {
            "workspace_id": proj_ctx.workspace.id,
            "project_id": proj_ctx.project.id,
            **TaskService._build_summary_dict(counts, due_soon_hours=due_soon_hours, as_of=now),
        }

    @staticmethod
    def get_workspace_workload(
        db: Session,
        actor: ActorIdentity,
        workspace_id: uuid.UUID,
        *,
        project_id: uuid.UUID | None = None,
        assignee_id: uuid.UUID | None = None,
        task_type: TaskType | None = None,
        due_soon_hours: int = 48,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        if project_id is not None:
            resolve_project_access(
                db,
                actor,
                project_id,
                expected_workspace_id=workspace_id,
                permission=ProjectPermission.VIEW_PROJECT,
            )
            return TaskService.get_project_workload(
                db,
                actor,
                project_id,
                assignee_id=assignee_id,
                task_type=task_type,
                due_soon_hours=due_soon_hours,
                limit=limit,
                offset=offset,
            )

        now = utc_now()
        due_soon_cutoff = now + timedelta(hours=due_soon_hours)
        ws_ctx = resolve_workspace_access(
            db,
            actor,
            workspace_id,
            permission=WorkspacePermission.VIEW_WORKSPACE,
        )

        scope = "workspace"
        target_member_id = assignee_id
        summary_assignee_filter = assignee_id
        if not ws_ctx.is_workspace_owner:
            if assignee_id is not None and assignee_id != actor.user_id:
                raise ForbiddenError(
                    "Only workspace owners may inspect other members' workload breakdowns.",
                    details={"workspace_id": str(workspace_id), "assignee_id": str(assignee_id)},
                )
            scope = "workspace_member_self"
            target_member_id = actor.user_id
            summary_assignee_filter = actor.user_id

        roster_stmt = (
            select(WorkspaceMembership, User)
            .join(User, User.id == WorkspaceMembership.user_id)
            .where(WorkspaceMembership.workspace_id == workspace_id)
        )
        if target_member_id is not None:
            roster_stmt = roster_stmt.where(WorkspaceMembership.user_id == target_member_id)
        else:
            roster_stmt = roster_stmt.where(
                WorkspaceMembership.status == MembershipStatus.ACTIVE,
                User.status == UserStatus.ACTIVE,
            )

        total_members = int(
            db.scalar(select(func.count()).select_from(roster_stmt.subquery())) or 0
        )
        if target_member_id is not None and total_members == 0:
            raise NotFoundError(
                "Workspace member not found.",
                details={"workspace_id": str(workspace_id), "user_id": str(target_member_id)},
            )

        paged_roster = db.execute(
            roster_stmt.order_by(User.full_name.asc(), User.id.asc()).limit(limit).offset(offset)
        ).all()
        paged_user_ids = [user.id for _, user in paged_roster]

        workload_map = TaskRepository.get_employee_workload_map(
            db,
            workspace_id=workspace_id,
            assignee_id=target_member_id,
            assignee_ids=paged_user_ids,
            task_type=task_type,
            now_utc=now,
            due_soon_cutoff_utc=due_soon_cutoff,
        )
        summary_counts = TaskRepository.get_summary_counts(
            db,
            workspace_id=workspace_id,
            assignee_id=summary_assignee_filter,
            task_type=task_type,
            now_utc=now,
            due_soon_cutoff_utc=due_soon_cutoff,
        )

        empty_counts = {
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
        items = [
            TaskService._build_workload_item(
                user=user,
                ws_membership=ws_member,
                proj_membership=None,
                counts=workload_map.get(user.id, empty_counts),
            )
            for ws_member, user in paged_roster
        ]
        return {
            "items": items,
            "total": total_members,
            "workspace_id": workspace_id,
            "project_id": None,
            "scope": scope,
            "summary": TaskService._build_summary_dict(
                summary_counts, due_soon_hours=due_soon_hours, as_of=now
            ),
            "due_soon_window_hours": due_soon_hours,
            "as_of": now,
        }

    @staticmethod
    def get_project_workload(
        db: Session,
        actor: ActorIdentity,
        project_id: uuid.UUID,
        *,
        assignee_id: uuid.UUID | None = None,
        task_type: TaskType | None = None,
        due_soon_hours: int = 48,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        now = utc_now()
        due_soon_cutoff = now + timedelta(hours=due_soon_hours)
        proj_ctx = resolve_project_access(
            db,
            actor,
            project_id,
            permission=ProjectPermission.VIEW_PROJECT,
        )
        workspace_id = proj_ctx.workspace.id
        is_manager = evaluate_project_permission(proj_ctx, ProjectPermission.MANAGE_TASKS).allowed

        scope = "project"
        target_member_id = assignee_id
        summary_assignee_filter = assignee_id
        if not is_manager:
            if assignee_id is not None and assignee_id != actor.user_id:
                raise ForbiddenError(
                    "Only project administrators may inspect other members' workload breakdowns.",
                    details={"project_id": str(project_id), "assignee_id": str(assignee_id)},
                )
            scope = "project_member_self"
            target_member_id = actor.user_id
            summary_assignee_filter = actor.user_id

        # Join active workspace members with optional ProjectMembership in SQL (zero N+1).
        pm_join = and_(
            ProjectMembership.workspace_id == WorkspaceMembership.workspace_id,
            ProjectMembership.project_id == project_id,
            ProjectMembership.user_id == WorkspaceMembership.user_id,
        )
        roster_stmt = (
            select(WorkspaceMembership, User, ProjectMembership)
            .join(User, User.id == WorkspaceMembership.user_id)
            .outerjoin(ProjectMembership, pm_join)
            .where(WorkspaceMembership.workspace_id == workspace_id)
        )
        if target_member_id is not None:
            roster_stmt = roster_stmt.where(
                WorkspaceMembership.user_id == target_member_id,
                or_(
                    ProjectMembership.id.is_not(None),
                    WorkspaceMembership.workspace_role == WorkspaceRole.OWNER,
                ),
            )
        else:
            roster_stmt = roster_stmt.where(
                WorkspaceMembership.status == MembershipStatus.ACTIVE,
                User.status == UserStatus.ACTIVE,
                or_(
                    and_(
                        ProjectMembership.id.is_not(None),
                        ProjectMembership.status == MembershipStatus.ACTIVE,
                    ),
                    and_(
                        ProjectMembership.id.is_(None),
                        WorkspaceMembership.workspace_role == WorkspaceRole.OWNER,
                    ),
                ),
            )

        total_members = int(
            db.scalar(select(func.count()).select_from(roster_stmt.subquery())) or 0
        )
        if target_member_id is not None and total_members == 0:
            raise NotFoundError(
                "Project member not found.",
                details={"project_id": str(project_id), "user_id": str(target_member_id)},
            )

        paged_roster = db.execute(
            roster_stmt.order_by(User.full_name.asc(), User.id.asc()).limit(limit).offset(offset)
        ).all()
        paged_user_ids = [user.id for _, user, _ in paged_roster]

        workload_map = TaskRepository.get_employee_workload_map(
            db,
            workspace_id=workspace_id,
            project_id=project_id,
            assignee_id=target_member_id,
            assignee_ids=paged_user_ids,
            task_type=task_type,
            now_utc=now,
            due_soon_cutoff_utc=due_soon_cutoff,
        )
        summary_counts = TaskRepository.get_summary_counts(
            db,
            workspace_id=workspace_id,
            project_id=project_id,
            assignee_id=summary_assignee_filter,
            task_type=task_type,
            now_utc=now,
            due_soon_cutoff_utc=due_soon_cutoff,
        )

        empty_counts = {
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
        items = [
            TaskService._build_workload_item(
                user=user,
                ws_membership=ws_member,
                proj_membership=pm,
                counts=workload_map.get(user.id, empty_counts),
            )
            for ws_member, user, pm in paged_roster
        ]
        return {
            "items": items,
            "total": total_members,
            "workspace_id": workspace_id,
            "project_id": project_id,
            "scope": scope,
            "summary": TaskService._build_summary_dict(
                summary_counts, due_soon_hours=due_soon_hours, as_of=now
            ),
            "due_soon_window_hours": due_soon_hours,
            "as_of": now,
        }

    @staticmethod
    def get_member_workload_in_workspace(
        db: Session,
        actor: ActorIdentity,
        workspace_id: uuid.UUID,
        target_user_id: uuid.UUID,
        *,
        task_type: TaskType | None = None,
        due_soon_hours: int = 48,
    ) -> dict[str, Any]:
        payload = TaskService.get_workspace_workload(
            db,
            actor,
            workspace_id,
            assignee_id=target_user_id,
            task_type=task_type,
            due_soon_hours=due_soon_hours,
            limit=1,
            offset=0,
        )
        return payload["items"][0]

    @staticmethod
    def get_member_workload_in_project(
        db: Session,
        actor: ActorIdentity,
        project_id: uuid.UUID,
        target_user_id: uuid.UUID,
        *,
        task_type: TaskType | None = None,
        due_soon_hours: int = 48,
    ) -> dict[str, Any]:
        payload = TaskService.get_project_workload(
            db,
            actor,
            project_id,
            assignee_id=target_user_id,
            task_type=task_type,
            due_soon_hours=due_soon_hours,
            limit=1,
            offset=0,
        )
        return payload["items"][0]

    @staticmethod
    def get_task(db: Session, actor: ActorIdentity, task_id: uuid.UUID) -> Task:
        task = TaskRepository.get_task_by_id(db, task_id)
        if task is None:
            raise NotFoundError("Task not found.")
        TaskService._ensure_task_readable(db, actor, task)
        return task

    @staticmethod
    def update_task(
        db: Session,
        actor: ActorIdentity,
        task_id: uuid.UUID,
        *,
        fields_set: set[str],
        title: str | None = None,
        description: str | None = None,
        task_type: TaskType | None = None,
        priority: TaskPriority | None = None,
        due_at: datetime | None = None,
        assignee_id: uuid.UUID | None = None,
        resource_type: TaskResourceType | None = None,
        resource_id: uuid.UUID | None = None,
        expected_version: int | None = None,
    ) -> Task:
        task = TaskRepository.get_task_by_id(db, task_id, for_update=True, load_actors=False)
        if task is None:
            raise NotFoundError("Task not found.")

        TaskService._resolve_scope(
            db,
            actor,
            workspace_id=task.workspace_id,
            project_id=task.project_id,
            require_manage=True,
        )
        TaskService._ensure_active_task(task)
        TaskService._check_expected_version(task, expected_version)

        changed: dict[str, Any] = {}
        new_title = task.title
        new_description = task.description
        new_priority = task.priority
        new_due = task.due_at
        new_assignee_id = task.assignee_id
        new_task_type = task.task_type
        new_resource_type = task.resource_type
        new_resource_id = task.resource_id
        new_ds_id = task.dataset_id
        new_ver_id = task.dataset_version_id
        new_dash_id = task.dashboard_id
        new_exp_id = task.export_job_id
        new_res_meta = task.resource_metadata

        if "title" in fields_set and title is not None and title != task.title:
            changed["title"] = {"from": task.title, "to": title}
            new_title = title
        if "description" in fields_set and description != task.description:
            changed["description_updated"] = True
            new_description = description
        if "priority" in fields_set and priority is not None and priority != task.priority:
            changed["priority"] = {"from": task.priority.value, "to": priority.value}
            new_priority = priority
        if "due_at" in fields_set:
            old_due = as_utc(task.due_at)
            if due_at != old_due:
                changed["due_at"] = {
                    "from": old_due.isoformat() if old_due else None,
                    "to": due_at.isoformat() if due_at else None,
                }
                new_due = due_at
        if "assignee_id" in fields_set and assignee_id != task.assignee_id:
            if task.status == TaskStatus.SUBMITTED and assignee_id is None:
                raise ConflictError("Cannot unassign a task that is awaiting review.")
            if (
                assignee_id is not None
                and task.reviewer_id == assignee_id
                and task.status == TaskStatus.REJECTED
            ):
                raise ConflictError(
                    "Cannot reassign a rejected task to its reviewer before rework begins."
                )
            TaskService._validate_assignee(
                db,
                workspace_id=task.workspace_id,
                project_id=task.project_id,
                assignee_id=assignee_id,
            )
            changed["assignee_id"] = {
                "from": str(task.assignee_id) if task.assignee_id else None,
                "to": str(assignee_id) if assignee_id else None,
            }
            new_assignee_id = assignee_id

        target_type = (
            task_type if ("task_type" in fields_set and task_type is not None) else task.task_type
        )
        target_res_type = resource_type if "resource_type" in fields_set else task.resource_type
        target_res_id = resource_id if "resource_id" in fields_set else task.resource_id

        if (
            "task_type" in fields_set
            or "resource_type" in fields_set
            or "resource_id" in fields_set
        ):
            if target_type == TaskType.ANALYTICS and task.project_id is None:
                raise ValidationError("ANALYTICS tasks must belong to a project.")
            ds_id, ver_id, dash_id, exp_id, res_meta = TaskService._resolve_resource_binding(
                db,
                workspace_id=task.workspace_id,
                project_id=task.project_id,
                task_type=target_type,
                resource_type=target_res_type,
                resource_id=target_res_id,
            )
            if (
                target_type != task.task_type
                or target_res_type != task.resource_type
                or target_res_id != task.resource_id
            ):
                changed["resource"] = {
                    "task_type": target_type.value,
                    "resource_type": target_res_type.value if target_res_type else None,
                    "resource_id": str(target_res_id) if target_res_id else None,
                }
                new_task_type = target_type
                new_resource_type = target_res_type
                new_resource_id = target_res_id
                new_ds_id = ds_id
                new_ver_id = ver_id
                new_dash_id = dash_id
                new_exp_id = exp_id
                new_res_meta = res_meta

        if changed:
            previous_assignee_id = task.assignee_id
            previous_due_utc = as_utc(task.due_at)
            TaskService._acquire_version_bump(db, task)
            task.title = new_title
            task.description = new_description
            task.priority = new_priority
            task.due_at = new_due
            task.assignee_id = new_assignee_id
            task.task_type = new_task_type
            task.resource_type = new_resource_type
            task.resource_id = new_resource_id
            task.dataset_id = new_ds_id
            task.dataset_version_id = new_ver_id
            task.dashboard_id = new_dash_id
            task.export_job_id = new_exp_id
            task.resource_metadata = new_res_meta
            update_event = TaskRepository.add_activity_event(
                db,
                workspace_id=task.workspace_id,
                project_id=task.project_id,
                task_id=task.id,
                actor_id=actor.user_id,
                event_type=TaskEventType.TASK_UPDATED,
                from_status=task.status,
                to_status=task.status,
                details=changed,
            )
            if "assignee_id" in changed:
                NotificationService.notify_task_assigned_or_reassigned(
                    db,
                    task=task,
                    actor=actor,
                    activity_event=update_event,
                    previous_assignee_id=previous_assignee_id,
                    new_assignee_id=new_assignee_id,
                )
            if "due_at" in changed:
                NotificationService.notify_task_deadline_changed(
                    db,
                    task=task,
                    actor=actor,
                    activity_event=update_event,
                    previous_due_at=previous_due_utc,
                    new_due_at=new_due,
                )
            TaskService._commit_mutation(db, task.id)

        loaded = TaskRepository.get_task_by_id(db, task.id)
        assert loaded is not None
        return loaded

    @staticmethod
    def assign_task(
        db: Session,
        actor: ActorIdentity,
        task_id: uuid.UUID,
        *,
        assignee_id: uuid.UUID | None,
        note: str | None = None,
        expected_version: int | None = None,
    ) -> Task:
        task = TaskRepository.get_task_by_id(db, task_id, for_update=True, load_actors=False)
        if task is None:
            raise NotFoundError("Task not found.")

        TaskService._resolve_scope(
            db,
            actor,
            workspace_id=task.workspace_id,
            project_id=task.project_id,
            require_manage=True,
        )
        TaskService._ensure_active_task(task)
        TaskService._check_expected_version(task, expected_version)

        if task.status == TaskStatus.SUBMITTED and assignee_id is None:
            raise ConflictError("Cannot clear assignee while a task submission is pending review.")
        if (
            assignee_id is not None
            and task.reviewer_id == assignee_id
            and task.status == TaskStatus.REJECTED
        ):
            raise ConflictError(
                "Cannot reassign a rejected task to its reviewer before rework begins."
            )

        TaskService._validate_assignee(
            db,
            workspace_id=task.workspace_id,
            project_id=task.project_id,
            assignee_id=assignee_id,
        )
        previous_assignee_id = task.assignee_id
        if previous_assignee_id != assignee_id:
            TaskService._acquire_version_bump(db, task)
            task.assignee_id = assignee_id
            assign_event = TaskRepository.add_activity_event(
                db,
                workspace_id=task.workspace_id,
                project_id=task.project_id,
                task_id=task.id,
                actor_id=actor.user_id,
                event_type=TaskEventType.TASK_ASSIGNED,
                from_status=task.status,
                to_status=task.status,
                details={
                    "from_assignee_id": str(previous_assignee_id) if previous_assignee_id else None,
                    "to_assignee_id": str(assignee_id) if assignee_id else None,
                    "note": note,
                },
            )
            NotificationService.notify_task_assigned_or_reassigned(
                db,
                task=task,
                actor=actor,
                activity_event=assign_event,
                previous_assignee_id=previous_assignee_id,
                new_assignee_id=assignee_id,
                note=note,
            )
            TaskService._commit_mutation(db, task.id)

        loaded = TaskRepository.get_task_by_id(db, task.id)
        assert loaded is not None
        return loaded

    @staticmethod
    def change_priority(
        db: Session,
        actor: ActorIdentity,
        task_id: uuid.UUID,
        *,
        priority: TaskPriority,
        expected_version: int | None = None,
    ) -> Task:
        task = TaskRepository.get_task_by_id(db, task_id, for_update=True, load_actors=False)
        if task is None:
            raise NotFoundError("Task not found.")

        TaskService._resolve_scope(
            db,
            actor,
            workspace_id=task.workspace_id,
            project_id=task.project_id,
            require_manage=True,
        )
        TaskService._ensure_active_task(task)
        TaskService._check_expected_version(task, expected_version)

        previous = task.priority
        if previous != priority:
            TaskService._acquire_version_bump(db, task)
            task.priority = priority
            TaskRepository.add_activity_event(
                db,
                workspace_id=task.workspace_id,
                project_id=task.project_id,
                task_id=task.id,
                actor_id=actor.user_id,
                event_type=TaskEventType.TASK_PRIORITY_CHANGED,
                from_status=task.status,
                to_status=task.status,
                details={"from_priority": previous.value, "to_priority": priority.value},
            )
            TaskService._commit_mutation(db, task.id)

        loaded = TaskRepository.get_task_by_id(db, task.id)
        assert loaded is not None
        return loaded

    @staticmethod
    def change_deadline(
        db: Session,
        actor: ActorIdentity,
        task_id: uuid.UUID,
        *,
        due_at: datetime | None,
        expected_version: int | None = None,
    ) -> Task:
        task = TaskRepository.get_task_by_id(db, task_id, for_update=True, load_actors=False)
        if task is None:
            raise NotFoundError("Task not found.")

        TaskService._resolve_scope(
            db,
            actor,
            workspace_id=task.workspace_id,
            project_id=task.project_id,
            require_manage=True,
        )
        TaskService._ensure_active_task(task)
        TaskService._check_expected_version(task, expected_version)

        previous_due = as_utc(task.due_at)
        if previous_due != due_at:
            TaskService._acquire_version_bump(db, task)
            task.due_at = due_at
            deadline_event = TaskRepository.add_activity_event(
                db,
                workspace_id=task.workspace_id,
                project_id=task.project_id,
                task_id=task.id,
                actor_id=actor.user_id,
                event_type=TaskEventType.TASK_DEADLINE_CHANGED,
                from_status=task.status,
                to_status=task.status,
                details={
                    "from_due_at": previous_due.isoformat() if previous_due else None,
                    "to_due_at": due_at.isoformat() if due_at else None,
                },
            )
            NotificationService.notify_task_deadline_changed(
                db,
                task=task,
                actor=actor,
                activity_event=deadline_event,
                previous_due_at=previous_due,
                new_due_at=due_at,
            )
            TaskService._commit_mutation(db, task.id)

        loaded = TaskRepository.get_task_by_id(db, task.id)
        assert loaded is not None
        return loaded

    @staticmethod
    def _ensure_assignee_caller(task: Task, actor: ActorIdentity) -> None:
        if task.assignee_id is None:
            raise ValidationError(
                "Task must be assigned to a member before work can start or be submitted.",
                details={"task_id": str(task.id)},
            )
        if task.assignee_id != actor.user_id:
            raise ForbiddenError(
                "Employees can only update progress or status on tasks assigned to them.",
                details={"task_id": str(task.id)},
            )

    @staticmethod
    def _transition_to_in_progress(
        db: Session,
        actor: ActorIdentity,
        task: Task,
        *,
        progress_percent: int | None,
        note: str | None,
    ) -> None:
        TaskService._ensure_assignee_caller(task, actor)
        if task.status not in {TaskStatus.PENDING, TaskStatus.REJECTED}:
            raise ValidationError(
                f"Cannot transition task from {task.status.value} to IN_PROGRESS.",
                details={
                    "from_status": task.status.value,
                    "to_status": TaskStatus.IN_PROGRESS.value,
                },
            )

        from_status = task.status
        TaskService._acquire_version_bump(db, task, expected_status=from_status)
        task.status = TaskStatus.IN_PROGRESS
        if task.started_at is None:
            task.started_at = utc_now()
        if from_status == TaskStatus.REJECTED:
            task.reviewer_id = None
            task.reviewed_at = None
            task.review_note = None
            task.rejection_reason = None
        if progress_percent is not None:
            task.progress_percent = progress_percent

        TaskRepository.add_activity_event(
            db,
            workspace_id=task.workspace_id,
            project_id=task.project_id,
            task_id=task.id,
            actor_id=actor.user_id,
            event_type=TaskEventType.TASK_STATUS_CHANGED,
            from_status=from_status,
            to_status=TaskStatus.IN_PROGRESS,
            details={"note": note, "progress_percent": task.progress_percent},
        )

    @staticmethod
    def _transition_to_submitted(
        db: Session,
        actor: ActorIdentity,
        task: Task,
        *,
        submission_note: str | None,
        progress_percent: int,
    ) -> None:
        TaskService._ensure_assignee_caller(task, actor)
        if task.status == TaskStatus.SUBMITTED:
            raise ConflictError(
                "Task has already been submitted and is awaiting review.",
                details={
                    "code": "TASK_ALREADY_SUBMITTED",
                    "task_id": str(task.id),
                    "status": task.status.value,
                },
            )
        if task.status != TaskStatus.IN_PROGRESS:
            raise ValidationError(
                f"Task must be IN_PROGRESS before submission "
                f"(current status: {task.status.value}).",
                details={"from_status": task.status.value, "to_status": TaskStatus.SUBMITTED.value},
            )

        from_status = task.status
        TaskService._acquire_version_bump(db, task, expected_status=TaskStatus.IN_PROGRESS)
        task.status = TaskStatus.SUBMITTED
        task.submitted_at = utc_now()
        task.submitted_by = actor.user_id
        task.submission_note = submission_note
        task.progress_percent = progress_percent
        task.reviewer_id = None
        task.reviewed_at = None
        task.review_note = None
        task.rejection_reason = None

        submit_event = TaskRepository.add_activity_event(
            db,
            workspace_id=task.workspace_id,
            project_id=task.project_id,
            task_id=task.id,
            actor_id=actor.user_id,
            event_type=TaskEventType.TASK_SUBMITTED,
            from_status=from_status,
            to_status=TaskStatus.SUBMITTED,
            details={"submission_note": submission_note, "progress_percent": task.progress_percent},
        )
        NotificationService.notify_task_submitted(
            db,
            task=task,
            actor=actor,
            activity_event=submit_event,
            submission_note=submission_note,
        )

    @staticmethod
    def _transition_to_approved(
        db: Session,
        actor: ActorIdentity,
        task: Task,
        *,
        review_note: str | None,
    ) -> None:
        TaskService._resolve_scope(
            db,
            actor,
            workspace_id=task.workspace_id,
            project_id=task.project_id,
            require_manage=True,
        )
        TaskService._ensure_not_self_review(task, actor)
        TaskService._ensure_active_task(task)
        if task.status != TaskStatus.SUBMITTED:
            raise ValidationError(
                f"Only SUBMITTED tasks can be approved (current status: {task.status.value}).",
                details={"from_status": task.status.value, "to_status": TaskStatus.APPROVED.value},
            )

        from_status = task.status
        TaskService._acquire_version_bump(db, task, expected_status=TaskStatus.SUBMITTED)
        task.status = TaskStatus.APPROVED
        task.reviewer_id = actor.user_id
        task.reviewed_at = utc_now()
        task.review_note = review_note
        task.rejection_reason = None
        task.progress_percent = 100

        approve_event = TaskRepository.add_activity_event(
            db,
            workspace_id=task.workspace_id,
            project_id=task.project_id,
            task_id=task.id,
            actor_id=actor.user_id,
            event_type=TaskEventType.TASK_APPROVED,
            from_status=from_status,
            to_status=TaskStatus.APPROVED,
            details={"review_note": review_note},
        )
        NotificationService.notify_task_approved(
            db,
            task=task,
            actor=actor,
            activity_event=approve_event,
            review_note=review_note,
        )

    @staticmethod
    def _transition_to_rejected(
        db: Session,
        actor: ActorIdentity,
        task: Task,
        *,
        rejection_reason: str | None,
        review_note: str | None,
    ) -> None:
        TaskService._resolve_scope(
            db,
            actor,
            workspace_id=task.workspace_id,
            project_id=task.project_id,
            require_manage=True,
        )
        TaskService._ensure_not_self_review(task, actor)
        TaskService._ensure_active_task(task)
        if task.status == TaskStatus.REJECTED:
            raise ConflictError(
                "Task submission has already been rejected.",
                details={
                    "code": "TASK_ALREADY_REVIEWED",
                    "task_id": str(task.id),
                    "status": task.status.value,
                },
            )
        if task.status != TaskStatus.SUBMITTED:
            raise ValidationError(
                f"Only SUBMITTED tasks can be rejected (current status: {task.status.value}).",
                details={"from_status": task.status.value, "to_status": TaskStatus.REJECTED.value},
            )
        reason = (rejection_reason or "").strip()
        if len(reason) < 3:
            raise ValidationError(
                "A rejection_reason (at least 3 characters) is required when rejecting "
                "a submission."
            )

        from_status = task.status
        TaskService._acquire_version_bump(db, task, expected_status=TaskStatus.SUBMITTED)
        task.status = TaskStatus.REJECTED
        task.reviewer_id = actor.user_id
        task.reviewed_at = utc_now()
        task.review_note = review_note
        task.rejection_reason = reason

        reject_event = TaskRepository.add_activity_event(
            db,
            workspace_id=task.workspace_id,
            project_id=task.project_id,
            task_id=task.id,
            actor_id=actor.user_id,
            event_type=TaskEventType.TASK_REJECTED,
            from_status=from_status,
            to_status=TaskStatus.REJECTED,
            details={"rejection_reason": reason, "review_note": review_note},
        )
        NotificationService.notify_task_rejected(
            db,
            task=task,
            actor=actor,
            activity_event=reject_event,
            rejection_reason=reason,
            review_note=review_note,
        )

    @staticmethod
    def _transition_to_cancelled(
        db: Session,
        actor: ActorIdentity,
        task: Task,
        *,
        reason: str | None,
    ) -> None:
        TaskService._resolve_scope(
            db,
            actor,
            workspace_id=task.workspace_id,
            project_id=task.project_id,
            require_manage=True,
        )
        TaskService._ensure_active_task(task)

        from_status = task.status
        TaskService._acquire_version_bump(db, task, expected_status=from_status)
        task.status = TaskStatus.CANCELLED
        task.cancelled_at = utc_now()
        task.cancelled_by = actor.user_id
        task.cancellation_reason = reason

        cancel_event = TaskRepository.add_activity_event(
            db,
            workspace_id=task.workspace_id,
            project_id=task.project_id,
            task_id=task.id,
            actor_id=actor.user_id,
            event_type=TaskEventType.TASK_CANCELLED,
            from_status=from_status,
            to_status=TaskStatus.CANCELLED,
            details={"reason": reason},
        )
        NotificationService.notify_task_cancelled(
            db,
            task=task,
            actor=actor,
            activity_event=cancel_event,
            reason=reason,
        )

    @staticmethod
    def update_status(
        db: Session,
        actor: ActorIdentity,
        task_id: uuid.UUID,
        *,
        target_status: TaskStatus,
        progress_percent: int | None = None,
        note: str | None = None,
        rejection_reason: str | None = None,
        expected_version: int | None = None,
    ) -> Task:
        task = TaskRepository.get_task_by_id(db, task_id, for_update=True, load_actors=False)
        if task is None:
            raise NotFoundError("Task not found.")

        TaskService._resolve_scope(
            db,
            actor,
            workspace_id=task.workspace_id,
            project_id=task.project_id,
            require_manage=False,
            require_active_project_for_mutation=True,
        )
        if target_status in {TaskStatus.IN_PROGRESS, TaskStatus.SUBMITTED}:
            TaskService._ensure_assignee_caller(task, actor)
        elif target_status in {TaskStatus.APPROVED, TaskStatus.REJECTED, TaskStatus.CANCELLED}:
            TaskService._resolve_scope(
                db,
                actor,
                workspace_id=task.workspace_id,
                project_id=task.project_id,
                require_manage=True,
            )
            if target_status in {TaskStatus.APPROVED, TaskStatus.REJECTED}:
                TaskService._ensure_not_self_review(task, actor)

        TaskService._ensure_active_task(task)
        TaskService._check_expected_version(task, expected_version)

        if target_status == task.status:
            if target_status == TaskStatus.SUBMITTED:
                raise ConflictError(
                    "Task has already been submitted and is awaiting review.",
                    details={"code": "TASK_ALREADY_SUBMITTED", "status": task.status.value},
                )
            raise ValidationError(
                f"Task is already in status {target_status.value}.",
                details={"status": target_status.value},
            )

        if target_status == TaskStatus.IN_PROGRESS:
            TaskService._transition_to_in_progress(
                db,
                actor,
                task,
                progress_percent=progress_percent,
                note=note,
            )
        elif target_status == TaskStatus.SUBMITTED:
            TaskService._transition_to_submitted(
                db,
                actor,
                task,
                submission_note=note,
                progress_percent=progress_percent if progress_percent is not None else 100,
            )
        elif target_status == TaskStatus.APPROVED:
            TaskService._transition_to_approved(db, actor, task, review_note=note)
        elif target_status == TaskStatus.REJECTED:
            TaskService._transition_to_rejected(
                db,
                actor,
                task,
                rejection_reason=rejection_reason,
                review_note=note,
            )
        elif target_status == TaskStatus.CANCELLED:
            TaskService._transition_to_cancelled(db, actor, task, reason=note)
        else:
            raise ValidationError(
                f"Direct transition to {target_status.value} is not permitted.",
                details={"from_status": task.status.value, "to_status": target_status.value},
            )

        TaskService._commit_mutation(db, task.id)
        loaded = TaskRepository.get_task_by_id(db, task.id)
        assert loaded is not None
        return loaded

    @staticmethod
    def submit_task(
        db: Session,
        actor: ActorIdentity,
        task_id: uuid.UUID,
        *,
        submission_note: str | None = None,
        progress_percent: int = 100,
        expected_version: int | None = None,
    ) -> Task:
        task = TaskRepository.get_task_by_id(db, task_id, for_update=True, load_actors=False)
        if task is None:
            raise NotFoundError("Task not found.")
        TaskService._resolve_scope(
            db,
            actor,
            workspace_id=task.workspace_id,
            project_id=task.project_id,
            require_manage=False,
            require_active_project_for_mutation=True,
        )
        TaskService._ensure_assignee_caller(task, actor)
        TaskService._ensure_active_task(task)
        TaskService._check_expected_version(task, expected_version)
        TaskService._transition_to_submitted(
            db,
            actor,
            task,
            submission_note=submission_note,
            progress_percent=progress_percent,
        )
        TaskService._commit_mutation(db, task.id)
        loaded = TaskRepository.get_task_by_id(db, task.id)
        assert loaded is not None
        return loaded

    @staticmethod
    def approve_task(
        db: Session,
        actor: ActorIdentity,
        task_id: uuid.UUID,
        *,
        review_note: str | None = None,
        expected_version: int | None = None,
    ) -> Task:
        task = TaskRepository.get_task_by_id(db, task_id, for_update=True, load_actors=False)
        if task is None:
            raise NotFoundError("Task not found.")
        TaskService._resolve_scope(
            db,
            actor,
            workspace_id=task.workspace_id,
            project_id=task.project_id,
            require_manage=True,
        )
        TaskService._ensure_not_self_review(task, actor)
        TaskService._check_expected_version(task, expected_version)
        TaskService._transition_to_approved(db, actor, task, review_note=review_note)
        TaskService._commit_mutation(db, task.id)
        loaded = TaskRepository.get_task_by_id(db, task.id)
        assert loaded is not None
        return loaded

    @staticmethod
    def reject_task(
        db: Session,
        actor: ActorIdentity,
        task_id: uuid.UUID,
        *,
        rejection_reason: str,
        review_note: str | None = None,
        expected_version: int | None = None,
    ) -> Task:
        task = TaskRepository.get_task_by_id(db, task_id, for_update=True, load_actors=False)
        if task is None:
            raise NotFoundError("Task not found.")
        TaskService._resolve_scope(
            db,
            actor,
            workspace_id=task.workspace_id,
            project_id=task.project_id,
            require_manage=True,
        )
        TaskService._ensure_not_self_review(task, actor)
        TaskService._check_expected_version(task, expected_version)
        TaskService._transition_to_rejected(
            db,
            actor,
            task,
            rejection_reason=rejection_reason,
            review_note=review_note,
        )
        TaskService._commit_mutation(db, task.id)
        loaded = TaskRepository.get_task_by_id(db, task.id)
        assert loaded is not None
        return loaded

    @staticmethod
    def cancel_task(
        db: Session,
        actor: ActorIdentity,
        task_id: uuid.UUID,
        *,
        reason: str | None = None,
        expected_version: int | None = None,
    ) -> Task:
        task = TaskRepository.get_task_by_id(db, task_id, for_update=True, load_actors=False)
        if task is None:
            raise NotFoundError("Task not found.")
        TaskService._resolve_scope(
            db,
            actor,
            workspace_id=task.workspace_id,
            project_id=task.project_id,
            require_manage=True,
        )
        TaskService._check_expected_version(task, expected_version)
        TaskService._transition_to_cancelled(db, actor, task, reason=reason)
        TaskService._commit_mutation(db, task.id)
        loaded = TaskRepository.get_task_by_id(db, task.id)
        assert loaded is not None
        return loaded

    @staticmethod
    def add_comment(
        db: Session,
        actor: ActorIdentity,
        task_id: uuid.UUID,
        *,
        body: str,
        progress_percent: int | None = None,
    ) -> TaskComment:
        task = TaskRepository.get_task_by_id(db, task_id, for_update=True, load_actors=False)
        if task is None:
            raise NotFoundError("Task not found.")

        ctx = TaskService._ensure_task_readable(db, actor, task)
        if isinstance(ctx, ProjectAccessContext) and ctx.project.status == ProjectStatus.ARCHIVED:
            raise ForbiddenError(
                "Project is archived; task comments are read-only.",
                details={"project_id": str(ctx.project.id)},
            )

        if progress_percent is not None:
            TaskService._ensure_active_task(task)
            if task.assignee_id != actor.user_id:
                raise ForbiddenError(
                    "Only the task assignee may update progress percentage via progress updates.",
                    details={"task_id": str(task.id)},
                )
            TaskService._acquire_version_bump(db, task)
            task.progress_percent = progress_percent

        comment = TaskComment(
            workspace_id=task.workspace_id,
            task_id=task.id,
            author_id=actor.user_id,
            body=body,
            progress_percent=progress_percent,
        )
        TaskRepository.create_comment(db, comment)
        comment_event = TaskRepository.add_activity_event(
            db,
            workspace_id=task.workspace_id,
            project_id=task.project_id,
            task_id=task.id,
            actor_id=actor.user_id,
            event_type=TaskEventType.COMMENT_ADDED,
            from_status=task.status,
            to_status=task.status,
            details={
                "comment_id": str(comment.id),
                "progress_percent": progress_percent,
            },
        )
        NotificationService.notify_task_comment_added(
            db,
            task=task,
            actor=actor,
            activity_event=comment_event,
            comment_id=comment.id,
            comment_body=body,
            progress_percent=progress_percent,
        )
        db.commit()
        loaded = TaskRepository.get_comment_by_id(db, comment.id, task_id=task.id)
        assert loaded is not None
        return loaded

    @staticmethod
    def list_comments(
        db: Session,
        actor: ActorIdentity,
        task_id: uuid.UUID,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[TaskComment], int]:
        task = TaskRepository.get_task_by_id(db, task_id, load_actors=False)
        if task is None:
            raise NotFoundError("Task not found.")
        TaskService._ensure_task_readable(db, actor, task)
        return TaskRepository.list_comments(
            db,
            workspace_id=task.workspace_id,
            task_id=task.id,
            limit=limit,
            offset=offset,
        )

    @staticmethod
    def update_comment(
        db: Session,
        actor: ActorIdentity,
        task_id: uuid.UUID,
        comment_id: uuid.UUID,
        *,
        fields_set: set[str],
        body: str | None = None,
        progress_percent: int | None = None,
    ) -> TaskComment:
        task = TaskRepository.get_task_by_id(db, task_id, for_update=True, load_actors=False)
        if task is None:
            raise NotFoundError("Task not found.")

        ctx = TaskService._ensure_task_readable(db, actor, task)
        if isinstance(ctx, ProjectAccessContext) and ctx.project.status == ProjectStatus.ARCHIVED:
            raise ForbiddenError(
                "Project is archived; task comments are read-only.",
                details={"project_id": str(ctx.project.id)},
            )

        comment = TaskRepository.get_comment_by_id(db, comment_id, task_id=task.id, for_update=True)
        if comment is None:
            raise NotFoundError("Task comment not found.")

        if comment.author_id != actor.user_id:
            raise ForbiddenError(
                "Users cannot modify another employee's task comment.",
                details={"comment_id": str(comment.id)},
            )

        if "progress_percent" in fields_set:
            if progress_percent is not None:
                TaskService._ensure_active_task(task)
                if task.assignee_id != actor.user_id:
                    raise ForbiddenError(
                        "Only the task assignee may set a progress percentage.",
                        details={"task_id": str(task.id)},
                    )
                TaskService._acquire_version_bump(db, task)
                task.progress_percent = progress_percent
            comment.progress_percent = progress_percent

        if "body" in fields_set and body is not None:
            comment.body = body

        comment.edited_at = utc_now()
        TaskRepository.add_activity_event(
            db,
            workspace_id=task.workspace_id,
            project_id=task.project_id,
            task_id=task.id,
            actor_id=actor.user_id,
            event_type=TaskEventType.COMMENT_UPDATED,
            from_status=task.status,
            to_status=task.status,
            details={"comment_id": str(comment.id)},
        )
        db.commit()
        loaded = TaskRepository.get_comment_by_id(db, comment.id, task_id=task.id)
        assert loaded is not None
        return loaded

    @staticmethod
    def update_progress(
        db: Session,
        actor: ActorIdentity,
        task_id: uuid.UUID,
        *,
        progress_percent: int,
        note: str | None = None,
        expected_version: int | None = None,
    ) -> Task:
        task = TaskRepository.get_task_by_id(db, task_id, for_update=True, load_actors=False)
        if task is None:
            raise NotFoundError("Task not found.")
        TaskService._resolve_scope(
            db,
            actor,
            workspace_id=task.workspace_id,
            project_id=task.project_id,
            require_manage=False,
            require_active_project_for_mutation=True,
        )
        TaskService._ensure_assignee_caller(task, actor)
        TaskService._ensure_active_task(task)
        TaskService._check_expected_version(task, expected_version)

        if task.status != TaskStatus.IN_PROGRESS:
            raise ValidationError(
                f"Progress can only be updated while task is IN_PROGRESS "
                f"(current status: {task.status.value}).",
                details={"status": task.status.value},
            )

        previous_progress = task.progress_percent
        if previous_progress != progress_percent or note is not None:
            TaskService._acquire_version_bump(db, task, expected_status=TaskStatus.IN_PROGRESS)
            task.progress_percent = progress_percent
            TaskRepository.add_activity_event(
                db,
                workspace_id=task.workspace_id,
                project_id=task.project_id,
                task_id=task.id,
                actor_id=actor.user_id,
                event_type=TaskEventType.TASK_UPDATED,
                from_status=task.status,
                to_status=task.status,
                details={
                    "progress_percent": {"from": previous_progress, "to": progress_percent},
                    "note": note,
                },
            )
            TaskService._commit_mutation(db, task.id)

        loaded = TaskRepository.get_task_by_id(db, task.id)
        assert loaded is not None
        return loaded

    @staticmethod
    def list_activity_events(
        db: Session,
        actor: ActorIdentity,
        task_id: uuid.UUID,
        *,
        event_type: TaskEventType | None = None,
        sort_order: str = "desc",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[TaskActivityEvent], int]:
        task = TaskRepository.get_task_by_id(db, task_id, load_actors=False)
        if task is None:
            raise NotFoundError("Task not found.")
        TaskService._ensure_task_readable(db, actor, task)
        return TaskRepository.list_activity_events(
            db,
            workspace_id=task.workspace_id,
            task_id=task.id,
            event_type=event_type,
            sort_order=sort_order,
            limit=limit,
            offset=offset,
        )
