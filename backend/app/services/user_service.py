"""Domain service for platform user identity records (non-authentication)."""

from __future__ import annotations

import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.models.enums import UserStatus
from app.models.user import User
from app.repositories.user_repository import UserRepository


def normalize_email(email: str) -> str:
    """Validate and normalize an email address for deterministic lookup and uniqueness."""
    cleaned = email.strip().lower()
    if not cleaned or "@" not in cleaned or len(cleaned) > 320:
        raise ValidationError("Invalid email address.", details={"field": "email"})
    local_part, _, domain_part = cleaned.partition("@")
    if not local_part or "." not in domain_part or domain_part.startswith("."):
        raise ValidationError("Invalid email address.", details={"field": "email"})
    return cleaned


class UserService:
    """Business operations for user identity records without authentication credentials."""

    @staticmethod
    def create_user(
        db: Session,
        *,
        email: str,
        full_name: str,
        status: UserStatus = UserStatus.ACTIVE,
    ) -> User:
        normalized_email = normalize_email(email)
        cleaned_name = " ".join(full_name.strip().split())
        if len(cleaned_name) < 2:
            raise ValidationError(
                "full_name must be at least 2 characters.",
                details={"field": "full_name"},
            )

        existing = UserRepository.get_by_email(db, normalized_email)
        if existing is not None:
            raise ConflictError(
                "A user identity with this email already exists.",
                details={"field": "email"},
            )

        try:
            user = UserRepository.create(
                db,
                email=normalized_email,
                full_name=cleaned_name,
                status=status,
            )
            db.commit()
            db.refresh(user)
            return user
        except IntegrityError as exc:
            db.rollback()
            raise ConflictError("A user identity with this email already exists.") from exc

    @staticmethod
    def get_user(db: Session, user_id: uuid.UUID) -> User:
        user = UserRepository.get_by_id(db, user_id)
        if user is None:
            raise NotFoundError("User identity not found.")
        return user

    @staticmethod
    def update_user_status(db: Session, user_id: uuid.UUID, status: UserStatus) -> User:
        user = UserService.get_user(db, user_id)
        UserRepository.update_status(db, user, status)
        db.commit()
        db.refresh(user)
        return user
