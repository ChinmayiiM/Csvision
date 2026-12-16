"""Idempotent development-only startup seed for demo workspace, project, and role accounts."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.enums import (
    MembershipStatus,
    ProjectRole,
    ProjectStatus,
    UserStatus,
    WorkspaceRole,
    WorkspaceStatus,
)
from app.models.user import User
from app.repositories.project_repository import ProjectRepository
from app.repositories.user_repository import UserRepository
from app.repositories.workspace_repository import WorkspaceRepository
from app.services.security_service import hash_password

logger = logging.getLogger(__name__)

DEMO_WORKSPACE_NAME = "Csvision Demo Workspace"
DEMO_WORKSPACE_SLUG = "csvision-demo-workspace"
DEMO_PROJECT_NAME = "Q1 Business Operations"
DEMO_PROJECT_SLUG = "q1-business-operations"

_DEMO_ACCOUNTS = (
    (
        "admin@analytics.dev",
        "Demo Admin",
        "Admin@1234",
        WorkspaceRole.OWNER,
        ProjectRole.ADMIN,
    ),
    (
        "editor@analytics.dev",
        "Demo Editor",
        "Editor@1234",
        WorkspaceRole.MEMBER,
        ProjectRole.EDITOR,
    ),
    (
        "viewer@analytics.dev",
        "Demo Viewer",
        "Viewer@1234",
        WorkspaceRole.MEMBER,
        ProjectRole.VIEWER,
    ),
)


def seed_demo_data_if_dev(db: Session, settings: Settings) -> bool:
    """Create demo workspace, project, and role accounts idempotently in development only."""
    if settings.APP_ENV != "development":
        return False

    now = datetime.now(UTC)
    users_by_email: dict[str, User] = {}

    for email, full_name, plain_password, _ws_role, _proj_role in _DEMO_ACCOUNTS:
        user = UserRepository.get_by_email(db, email)
        if user is None:
            user = User(
                email=email,
                full_name=full_name,
                status=UserStatus.ACTIVE,
                password_hash=hash_password(plain_password),
                password_changed_at=now,
                email_verified_at=now,
                failed_login_attempts=0,
            )
            db.add(user)
            db.flush()
        users_by_email[email] = user

    workspace = WorkspaceRepository.get_by_slug(db, DEMO_WORKSPACE_SLUG)
    if workspace is None:
        workspace = WorkspaceRepository.create(
            db,
            name=DEMO_WORKSPACE_NAME,
            slug=DEMO_WORKSPACE_SLUG,
            description="Sample workspace with pre-seeded Admin, Editor, and Viewer accounts.",
            status=WorkspaceStatus.ACTIVE,
        )

    for email, _full_name, _plain_password, ws_role, _proj_role in _DEMO_ACCOUNTS:
        user = users_by_email[email]
        existing_wm = WorkspaceRepository.get_membership(db, workspace.id, user.id)
        if existing_wm is None:
            WorkspaceRepository.add_membership(
                db,
                workspace_id=workspace.id,
                user_id=user.id,
                workspace_role=ws_role,
                status=MembershipStatus.ACTIVE,
            )

    admin_user = users_by_email["admin@analytics.dev"]
    project = ProjectRepository.get_by_slug(db, workspace.id, DEMO_PROJECT_SLUG)
    if project is None:
        project = ProjectRepository.create(
            db,
            workspace_id=workspace.id,
            name=DEMO_PROJECT_NAME,
            slug=DEMO_PROJECT_SLUG,
            description="Q1 business CSV datasets, role assignments, and interactive dashboards.",
            created_by=admin_user.id,
            status=ProjectStatus.ACTIVE,
        )

    for email, _full_name, _plain_password, _ws_role, proj_role in _DEMO_ACCOUNTS:
        user = users_by_email[email]
        existing_pm = ProjectRepository.get_membership(db, workspace.id, project.id, user.id)
        if existing_pm is None:
            ProjectRepository.add_membership(
                db,
                workspace_id=workspace.id,
                project_id=project.id,
                user_id=user.id,
                role=proj_role,
                status=MembershipStatus.ACTIVE,
            )

    db.commit()
    logger.info(
        "Development demo seed ensured",
        extra={"workspace_slug": DEMO_WORKSPACE_SLUG, "project_slug": DEMO_PROJECT_SLUG},
    )
    return True
