"""Unit tests for user identity records, normalization, uniqueness, and status lifecycle."""

from __future__ import annotations

import uuid

import pytest
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.models.enums import UserStatus
from app.services.user_service import UserService
from sqlalchemy.orm import Session


def test_user_creation_normalizes_email_and_name(db_session: Session) -> None:
    user = UserService.create_user(
        db_session,
        email="  Alice.Smith@Example.COM  ",
        full_name="  Alice   Smith  ",
    )
    assert user.email == "alice.smith@example.com"
    assert user.full_name == "Alice Smith"
    assert user.status == UserStatus.ACTIVE


def test_duplicate_email_rejected_case_insensitively(db_session: Session) -> None:
    UserService.create_user(
        db_session,
        email="bob@example.com",
        full_name="Bob Jones",
    )

    with pytest.raises(ConflictError, match="already exists"):
        UserService.create_user(
            db_session,
            email="BOB@example.com",
            full_name="Bobby Jones",
        )


@pytest.mark.parametrize("bad_email", ["", "not-an-email", "user@localhost", "@domain.com"])
def test_invalid_email_rejected(db_session: Session, bad_email: str) -> None:
    with pytest.raises(ValidationError):
        UserService.create_user(db_session, email=bad_email, full_name="Valid Name")


def test_user_status_updates_and_missing_user(db_session: Session) -> None:
    user = UserService.create_user(
        db_session,
        email="carol@example.com",
        full_name="Carol White",
    )
    suspended = UserService.update_user_status(db_session, user.id, UserStatus.SUSPENDED)
    assert suspended.status == UserStatus.SUSPENDED

    inactive = UserService.update_user_status(db_session, user.id, UserStatus.INACTIVE)
    assert inactive.status == UserStatus.INACTIVE

    with pytest.raises(NotFoundError):
        UserService.get_user(db_session, uuid.uuid4())
