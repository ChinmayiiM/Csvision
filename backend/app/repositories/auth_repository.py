"""Data-access layer for authenticated sessions and single-use auth tokens."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models.auth import AuthOneTimeToken, AuthSession
from app.models.enums import AuthTokenPurpose


class AuthRepository:
    """Encapsulates persistence for AuthSession and AuthOneTimeToken records."""

    @staticmethod
    def create_session(db: Session, session_row: AuthSession) -> AuthSession:
        db.add(session_row)
        db.flush()
        return session_row

    @staticmethod
    def get_session_by_id(
        db: Session, session_id: uuid.UUID, *, for_update: bool = False
    ) -> AuthSession | None:
        stmt = select(AuthSession).where(AuthSession.id == session_id)
        if for_update:
            stmt = stmt.with_for_update()
        return db.scalar(stmt)

    @staticmethod
    def get_session_by_refresh_hash(
        db: Session, token_hash: str, *, for_update: bool = False
    ) -> AuthSession | None:
        stmt = select(AuthSession).where(AuthSession.refresh_token_hash == token_hash)
        if for_update:
            stmt = stmt.with_for_update()
        return db.scalar(stmt)

    @staticmethod
    def revoke_session_family(
        db: Session,
        family_id: uuid.UUID,
        *,
        revoked_at: datetime,
        reason: str,
    ) -> int:
        res = db.execute(
            update(AuthSession)
            .where(AuthSession.family_id == family_id, AuthSession.revoked_at.is_(None))
            .values(revoked_at=revoked_at, revoked_reason=reason, updated_at=revoked_at)
        )
        return int(res.rowcount or 0)

    @staticmethod
    def revoke_all_user_sessions(
        db: Session,
        user_id: uuid.UUID,
        *,
        revoked_at: datetime,
        reason: str,
        exclude_session_id: uuid.UUID | None = None,
    ) -> int:
        stmt = update(AuthSession).where(
            AuthSession.user_id == user_id,
            AuthSession.revoked_at.is_(None),
        )
        if exclude_session_id is not None:
            stmt = stmt.where(AuthSession.id != exclude_session_id)
        res = db.execute(
            stmt.values(revoked_at=revoked_at, revoked_reason=reason, updated_at=revoked_at)
        )
        return int(res.rowcount or 0)

    @staticmethod
    def create_one_time_token(db: Session, token_row: AuthOneTimeToken) -> AuthOneTimeToken:
        db.add(token_row)
        db.flush()
        return token_row

    @staticmethod
    def invalidate_active_tokens(
        db: Session,
        *,
        user_id: uuid.UUID,
        purpose: AuthTokenPurpose,
        consumed_at: datetime,
    ) -> int:
        res = db.execute(
            update(AuthOneTimeToken)
            .where(
                AuthOneTimeToken.user_id == user_id,
                AuthOneTimeToken.token_purpose == purpose,
                AuthOneTimeToken.consumed_at.is_(None),
            )
            .values(consumed_at=consumed_at, updated_at=consumed_at)
        )
        return int(res.rowcount or 0)

    @staticmethod
    def get_one_time_token_by_hash(
        db: Session,
        token_hash: str,
        *,
        purpose: AuthTokenPurpose,
        for_update: bool = False,
    ) -> AuthOneTimeToken | None:
        stmt = select(AuthOneTimeToken).where(
            AuthOneTimeToken.token_hash == token_hash,
            AuthOneTimeToken.token_purpose == purpose,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return db.scalar(stmt)

    @staticmethod
    def consume_one_time_token_atomic(
        db: Session,
        token_id: uuid.UUID,
        *,
        consumed_at: datetime,
    ) -> bool:
        """Atomically mark an unused one-time token consumed (prevents replay races)."""
        res = db.execute(
            update(AuthOneTimeToken)
            .where(
                AuthOneTimeToken.id == token_id,
                AuthOneTimeToken.consumed_at.is_(None),
            )
            .values(consumed_at=consumed_at, updated_at=consumed_at)
        )
        return (res.rowcount or 0) == 1
