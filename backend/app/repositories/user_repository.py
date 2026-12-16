"""Repository for User identity records."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.enums import UserStatus
from app.models.user import User


class UserRepository:
    """Data-access operations for platform user identity records."""

    @staticmethod
    def get_by_id(db: Session, user_id: uuid.UUID) -> User | None:
        return db.get(User, user_id)

    @staticmethod
    def get_by_email(db: Session, email: str) -> User | None:
        normalized = email.strip().lower()
        stmt = select(User).where(User.email == normalized)
        return db.scalar(stmt)

    @staticmethod
    def create(
        db: Session,
        *,
        email: str,
        full_name: str,
        status: UserStatus = UserStatus.ACTIVE,
    ) -> User:
        user = User(
            email=email.strip().lower(),
            full_name=" ".join(full_name.strip().split()),
            status=status,
        )
        db.add(user)
        db.flush()
        return user

    @staticmethod
    def update_status(db: Session, user: User, status: UserStatus) -> User:
        user.status = status
        db.flush()
        return user
