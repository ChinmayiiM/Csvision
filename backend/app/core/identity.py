"""Isolated test-only identity fallback (forbidden in development, staging, and production)."""

from __future__ import annotations

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import ConfigurationError, ForbiddenError, UnauthorizedError
from app.models.enums import UserStatus
from app.repositories.user_repository import UserRepository
from app.services.permission_service import ActorIdentity


def resolve_development_actor(db: Session, settings: Settings) -> ActorIdentity:
    """Resolve the fixed test identity strictly inside isolated APP_ENV=test suites.

    All development, staging, and production executions require real authenticated sessions.
    """
    if settings.APP_ENV != "test":
        if settings.DEV_IDENTITY_ENABLED:
            raise ConfigurationError(
                "Development identity bypass is strictly prohibited outside APP_ENV=test."
            )
        raise UnauthorizedError(
            "Authentication is required.",
            code="AUTHENTICATION_REQUIRED",
        )

    if not settings.DEV_IDENTITY_ENABLED:
        raise UnauthorizedError(
            "Authentication is required.",
            code="AUTHENTICATION_REQUIRED",
        )

    user = UserRepository.get_by_email(db, settings.DEV_IDENTITY_EMAIL)
    if user is None:
        try:
            user = UserRepository.create(
                db,
                email=settings.DEV_IDENTITY_EMAIL,
                full_name=settings.DEV_IDENTITY_FULL_NAME,
                status=UserStatus.ACTIVE,
            )
            db.commit()
            db.refresh(user)
        except IntegrityError:
            db.rollback()
            user = UserRepository.get_by_email(db, settings.DEV_IDENTITY_EMAIL)
            if user is None:
                raise

    if user.status != UserStatus.ACTIVE or user.disabled_at is not None:
        raise ForbiddenError("Configured test identity is inactive or suspended.")

    return ActorIdentity(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        status=user.status,
        auth_mode="development_fixed",
    )
