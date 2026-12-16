"""Project lifecycle and project membership APIs."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_actor, get_db
from app.models.enums import MembershipStatus, ProjectRole
from app.models.project_membership import ProjectMembership
from app.models.user import User
from app.schemas.common import PaginatedResponse, PaginationMeta
from app.schemas.project import (
    ProjectMemberAddRequest,
    ProjectMemberResponse,
    ProjectMemberUpdateRequest,
    ProjectResponse,
    ProjectUpdateRequest,
)
from app.services.permission_service import ActorIdentity
from app.services.project_service import ProjectService

router = APIRouter(prefix="/projects", tags=["Projects"])


def _to_project_member_response(membership: ProjectMembership, user: User) -> ProjectMemberResponse:
    return ProjectMemberResponse(
        id=membership.id,
        workspace_id=membership.workspace_id,
        project_id=membership.project_id,
        user_id=membership.user_id,
        email=user.email,
        full_name=user.full_name,
        user_status=user.status,
        role=membership.role,
        status=membership.status,
        created_at=membership.created_at,
        updated_at=membership.updated_at,
    )


@router.get(
    "/{project_id}",
    response_model=ProjectResponse,
    summary="Retrieve project details",
)
def get_project(
    project_id: uuid.UUID,
    workspace_id: uuid.UUID | None = Query(default=None),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> ProjectResponse:
    project = ProjectService.get_project(
        db,
        actor,
        project_id,
        expected_workspace_id=workspace_id,
    )
    return ProjectResponse.model_validate(project)


@router.patch(
    "/{project_id}",
    response_model=ProjectResponse,
    summary="Update project settings or restore/archive status",
)
def update_project(
    project_id: uuid.UUID,
    payload: ProjectUpdateRequest,
    workspace_id: uuid.UUID | None = Query(default=None),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> ProjectResponse:
    project = ProjectService.update_project(
        db,
        actor,
        project_id,
        name=payload.name,
        description=payload.description,
        description_set="description" in payload.model_fields_set,
        status=payload.status,
        expected_workspace_id=workspace_id,
    )
    return ProjectResponse.model_validate(project)


@router.delete(
    "/{project_id}",
    response_model=ProjectResponse,
    summary="Archive a project (soft deletion)",
)
def archive_project(
    project_id: uuid.UUID,
    workspace_id: uuid.UUID | None = Query(default=None),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> ProjectResponse:
    project = ProjectService.archive_project(
        db,
        actor,
        project_id,
        expected_workspace_id=workspace_id,
    )
    return ProjectResponse.model_validate(project)


@router.get(
    "/{project_id}/members",
    response_model=PaginatedResponse[ProjectMemberResponse],
    tags=["Project Memberships"],
    summary="List project members",
)
def list_project_members(
    project_id: uuid.UUID,
    workspace_id: uuid.UUID | None = Query(default=None),
    role: ProjectRole | None = Query(default=None),
    status_filter: MembershipStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> PaginatedResponse[ProjectMemberResponse]:
    rows, total = ProjectService.list_members(
        db,
        actor,
        project_id,
        role=role,
        status=status_filter,
        limit=limit,
        offset=offset,
        expected_workspace_id=workspace_id,
    )
    return PaginatedResponse(
        items=[_to_project_member_response(membership, user) for membership, user in rows],
        meta=PaginationMeta(total=total, limit=limit, offset=offset),
    )


@router.post(
    "/{project_id}/members",
    response_model=ProjectMemberResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Project Memberships"],
    summary="Assign a workspace member to a project",
)
def add_project_member(
    project_id: uuid.UUID,
    payload: ProjectMemberAddRequest,
    workspace_id: uuid.UUID | None = Query(default=None),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> ProjectMemberResponse:
    membership, user = ProjectService.add_member(
        db,
        actor,
        project_id,
        user_id=payload.user_id,
        role=payload.role,
        expected_workspace_id=workspace_id,
    )
    return _to_project_member_response(membership, user)


@router.patch(
    "/{project_id}/members/{user_id}",
    response_model=ProjectMemberResponse,
    tags=["Project Memberships"],
    summary="Update a project member's role or status",
)
def update_project_member(
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    payload: ProjectMemberUpdateRequest,
    workspace_id: uuid.UUID | None = Query(default=None),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> ProjectMemberResponse:
    membership, user = ProjectService.update_member(
        db,
        actor,
        project_id,
        user_id,
        role=payload.role,
        status=payload.status,
        expected_workspace_id=workspace_id,
    )
    return _to_project_member_response(membership, user)


@router.delete(
    "/{project_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    tags=["Project Memberships"],
    summary="Remove a member from a project",
)
def remove_project_member(
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    workspace_id: uuid.UUID | None = Query(default=None),
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> Response:
    ProjectService.remove_member(
        db,
        actor,
        project_id,
        user_id,
        expected_workspace_id=workspace_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
