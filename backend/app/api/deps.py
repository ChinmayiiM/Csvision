"""Shared FastAPI dependencies."""

from __future__ import annotations

from collections.abc import Generator

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.exceptions import UnauthorizedError
from app.core.identity import resolve_development_actor
from app.db.session import get_session_factory
from app.services.auth_service import AuthService
from app.services.permission_service import ActorIdentity
from app.storage.base import StorageBackend
from app.storage.factory import get_storage_backend


def get_app_settings(request: Request) -> Settings:
    """Dependency returning application settings attached to app state or global cache."""
    return getattr(request.app.state, "settings", None) or get_settings()


def get_db(request: Request) -> Generator[Session, None, None]:
    """Dependency yielding a scoped database session bound to app state or global factory."""
    session_factory = getattr(request.app.state, "session_factory", None) or get_session_factory()
    db = session_factory()
    try:
        yield db
    finally:
        db.close()


def get_storage(settings: Settings = Depends(get_app_settings)) -> StorageBackend:
    """Dependency returning the configured StorageBackend."""
    return get_storage_backend(settings)


def get_current_actor(
    request: Request,
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
) -> ActorIdentity:
    """Authenticate caller from Bearer JWT access token and live server-side session.

    In APP_ENV=test only (when DEV_IDENTITY_ENABLED=True and no Authorization header is supplied),
    falls back to the isolated test fixture identity. Development, staging, and production always
    require a valid authenticated session.
    """
    auth_header = request.headers.get("authorization")
    if auth_header:
        parts = auth_header.strip().split(" ", 1)
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
            raise UnauthorizedError(
                "Malformed Authorization header. Expected 'Bearer <token>'.",
                code="INVALID_TOKEN",
            )
        return AuthService.resolve_actor_from_access_token(db, settings, parts[1].strip())

    if settings.APP_ENV == "test" and settings.DEV_IDENTITY_ENABLED:
        return resolve_development_actor(db, settings)

    raise UnauthorizedError("Authentication is required.", code="AUTHENTICATION_REQUIRED")


__all__ = [
    "ActorIdentity",
    "Session",
    "get_app_settings",
    "get_current_actor",
    "get_db",
    "get_storage",
]
