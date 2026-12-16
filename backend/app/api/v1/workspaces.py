"""Workspace, workspace membership, and workspace-scoped project creation/listing APIs."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_actor, get_db
from app.models.enums import MembershipStatus, ProjectStatus, WorkspaceRole, WorkspaceStatus
from app.models.project_membership import ProjectMembership  # noqa: F401
from app.models.user import User
from app.models.workspace_membership import WorkspaceMembership
from app.schemas.common import PaginatedResponse, PaginationMeta
from app.schemas.project import ProjectCreateRequest, ProjectResponse
from app.schemas.workspace import (
    WorkspaceCreateRequest,
    WorkspaceMemberAddRequest,
    WorkspaceMemberResponse,
    WorkspaceMemberUpdateRequest,
    WorkspaceResponse,
    WorkspaceUpdateRequest,
)
from app.services.permission_service import ActorIdentity
from app.services.project_service import ProjectService
from app.services.workspace_service import WorkspaceService

router = APIRouter(prefix="/workspaces", tags=["Workspaces"])


def _to_workspace_member_response(
    membership: WorkspaceMembership, user: User
) -> WorkspaceMemberResponse:
    return WorkspaceMemberResponse(
        id=membership.id,
        workspace_id=membership.workspace_id,
        user_id=membership.user_id,
        email=user.email,
        full_name=user.full_name,
        user_status=user.status,
        workspace_role=membership.workspace_role,
        status=membership.status,
        created_at=membership.created_at,
        updated_at=membership.updated_at,
    )


@router.post(
    "",
    response_model=WorkspaceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a workspace",
)
def create_workspace(
    payload: WorkspaceCreateRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> WorkspaceResponse:
    workspace = WorkspaceService.create_workspace(
        db,
        actor,
        name=payload.name,
        slug=payload.slug,
        description=payload.description,
    )
    return WorkspaceResponse.model_validate(workspace)


@router.get(
    "",
    response_model=PaginatedResponse[WorkspaceResponse],
    summary="List accessible workspaces",
)
def list_workspaces(
    status_filter: WorkspaceStatus | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None, max_length=120),
    sort_by: Literal["created_at", "name"] = Query(default="created_at"),
    sort_order: Literal["asc", "desc"] = Query(default="desc"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> PaginatedResponse[WorkspaceResponse]:
    items, total = WorkspaceService.list_workspaces(
        db,
        actor,
        status=status_filter,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse(
        items=[WorkspaceResponse.model_validate(item) for item in items],
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@router.get(
    "/{workspace_id}",
    response_model=WorkspaceResponse,
    summary="Retrieve a workspace",
)
def get_workspace(
    workspace_id: uuid.UUID,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> WorkspaceResponse:
    workspace = WorkspaceService.get_workspace(db, actor, workspace_id)
    return WorkspaceResponse.model_validate(workspace)


@router.patch(
    "/{workspace_id}",
    response_model=WorkspaceResponse,
    summary="Update workspace settings or status",
)
def update_workspace(
    workspace_id: uuid.UUID,
    payload: WorkspaceUpdateRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> WorkspaceResponse:
    workspace = WorkspaceService.update_workspace(
        db,
        actor,
        workspace_id,
        name=payload.name,
        description=payload.description,
        description_set="description" in payload.model_fields_set,
        status=payload.status,
    )
    return WorkspaceResponse.model_validate(workspace)


@router.get(
    "/{workspace_id}/members",
    response_model=PaginatedResponse[WorkspaceMemberResponse],
    summary="List workspace members",
)
def list_workspace_members(
    workspace_id: uuid.UUID,
    workspace_role: WorkspaceRole | None = Query(default=None),
    status_filter: MembershipStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> PaginatedResponse[WorkspaceMemberResponse]:
    rows, total = WorkspaceService.list_members(
        db,
        actor,
        workspace_id,
        role=workspace_role,
        status=status_filter,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse(
        items=[_to_workspace_member_response(membership, user) for membership, user in rows],
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@router.post(
    "/{workspace_id}/members",
    response_model=WorkspaceMemberResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a member to a workspace",
)
def add_workspace_member(
    workspace_id: uuid.UUID,
    payload: WorkspaceMemberAddRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> WorkspaceMemberResponse:
    membership, user = WorkspaceService.add_member(
        db,
        actor,
        workspace_id,
        email=str(payload.email),
        full_name=payload.full_name,
        workspace_role=payload.workspace_role,
    )
    return _to_workspace_member_response(membership, user)


@router.patch(
    "/{workspace_id}/members/{user_id}",
    response_model=WorkspaceMemberResponse,
    summary="Update a workspace member's role or status",
)
def update_workspace_member(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    payload: WorkspaceMemberUpdateRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> WorkspaceMemberResponse:
    membership, user = WorkspaceService.update_member(
        db,
        actor,
        workspace_id,
        user_id,
        workspace_role=payload.workspace_role,
        status=payload.status,
    )
    return _to_workspace_member_response(membership, user)


@router.delete(
    "/{workspace_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a member from a workspace",
)
def remove_workspace_member(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> Response:
    WorkspaceService.remove_member(db, actor, workspace_id, user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{workspace_id}/projects",
    response_model=ProjectResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Projects"],
    summary="Create a project within a workspace",
)
def create_workspace_project(
    workspace_id: uuid.UUID,
    payload: ProjectCreateRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> ProjectResponse:
    project = ProjectService.create_project(
        db,
        actor,
        workspace_id,
        name=payload.name,
        slug=payload.slug,
        description=payload.description,
    )
    return ProjectResponse.model_validate(project)


@router.get(
    "/{workspace_id}/projects",
    response_model=PaginatedResponse[ProjectResponse],
    tags=["Projects"],
    summary="List accessible projects in a workspace",
)
def list_workspace_projects(
    workspace_id: uuid.UUID,
    status_filter: ProjectStatus | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None, max_length=150),
    sort_by: Literal["created_at", "name", "updated_at"] = Query(default="created_at"),
    sort_order: Literal["asc", "desc"] = Query(default="desc"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> PaginatedResponse[ProjectResponse]:
    items, total = ProjectService.list_workspace_projects(
        db,
        actor,
        workspace_id,
        status=status_filter,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse(
        items=[ProjectResponse.model_validate(item) for item in items],
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
    )
