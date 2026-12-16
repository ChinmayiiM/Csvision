"""Authentication, session rotation, invitation, activation, and password recovery service."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    UnauthorizedError,
    ValidationError,
)
from app.models.auth import AuthOneTimeToken, AuthSession
from app.models.enums import (
    AuthTokenPurpose,
    MembershipStatus,
    UserStatus,
    WorkspaceRole,
)
from app.models.user import User
from app.models.workspace_membership import WorkspaceMembership
from app.repositories.auth_repository import AuthRepository
from app.repositories.user_repository import UserRepository
from app.repositories.workspace_repository import WorkspaceRepository
from app.services.email_service import EmailDeliveryResult, get_email_provider
from app.services.permission_service import ActorIdentity, WorkspacePermission
from app.services.scoping_service import resolve_workspace_access
from app.services.security_service import (
    create_access_token,
    decode_access_token,
    generate_opaque_token,
    hash_password,
    hash_token,
    validate_password_strength,
    verify_password,
)

logger = logging.getLogger("app.auth")


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _clean_user_agent(user_agent: str | None) -> str | None:
    if not user_agent:
        return None
    return user_agent.strip()[:255] or None


def _clean_ip(ip_address: str | None) -> str | None:
    if not ip_address:
        return None
    return ip_address.strip()[:64] or None


class AuthService:
    """Core authentication and session lifecycle orchestration."""

    @staticmethod
    def get_auth_status(db: Session, settings: Settings) -> dict[str, object]:
        pw_user_count = int(
            db.scalar(
                select(func.count()).where(
                    User.password_hash.is_not(None),
                    User.status == UserStatus.ACTIVE,
                )
            )
            or 0
        )
        return {
            "bootstrap_required": pw_user_count == 0,
            "registration_enabled": settings.AUTH_SELF_REGISTRATION_ENABLED,
            "email_verification_required": settings.AUTH_REQUIRE_EMAIL_VERIFICATION,
            "email_provider_configured": settings.AUTH_EMAIL_PROVIDER != "none",
            "password_min_length": settings.AUTH_PASSWORD_MIN_LENGTH,
        }

    @staticmethod
    def _issue_session_tokens(
        db: Session,
        settings: Settings,
        user: User,
        *,
        family_id: uuid.UUID | None = None,
        user_agent: str | None = None,
        ip_address: str | None = None,
    ) -> tuple[AuthSession, str, str, int]:
        now = _utc_now()
        raw_refresh = generate_opaque_token(48)
        refresh_hash = hash_token(raw_refresh)
        session_row = AuthSession(
            id=uuid.uuid4(),
            user_id=user.id,
            family_id=family_id or uuid.uuid4(),
            refresh_token_hash=refresh_hash,
            user_agent=_clean_user_agent(user_agent),
            ip_address=_clean_ip(ip_address),
            last_used_at=now,
            expires_at=now + timedelta(days=settings.AUTH_REFRESH_TOKEN_DAYS),
        )
        AuthRepository.create_session(db, session_row)
        access_token, expires_in = create_access_token(
            settings,
            user_id=user.id,
            session_id=session_row.id,
            email=user.email,
        )
        return session_row, access_token, raw_refresh, expires_in

    @staticmethod
    def _issue_one_time_token(
        db: Session,
        *,
        user_id: uuid.UUID,
        purpose: AuthTokenPurpose,
        ttl: timedelta,
        workspace_id: uuid.UUID | None = None,
        created_by: uuid.UUID | None = None,
    ) -> tuple[AuthOneTimeToken, str]:
        now = _utc_now()
        AuthRepository.invalidate_active_tokens(
            db, user_id=user_id, purpose=purpose, consumed_at=now
        )
        raw_token = generate_opaque_token(32)
        row = AuthOneTimeToken(
            id=uuid.uuid4(),
            user_id=user_id,
            token_purpose=purpose,
            token_hash=hash_token(raw_token),
            workspace_id=workspace_id,
            created_by=created_by,
            expires_at=now + ttl,
        )
        AuthRepository.create_one_time_token(db, row)
        return row, raw_token

    @staticmethod
    def register(
        db: Session,
        settings: Settings,
        *,
        full_name: str,
        email: str,
        password: str,
        user_agent: str | None = None,
        ip_address: str | None = None,
    ) -> tuple[User, bool, EmailDeliveryResult | None, tuple[AuthSession, str, str, int] | None]:
        if not settings.AUTH_SELF_REGISTRATION_ENABLED:
            raise ForbiddenError(
                "Self-registration is disabled. Request an employee invitation instead.",
                code="REGISTRATION_DISABLED",
            )

        normalized_email = email.strip().lower()
        clean_name = " ".join(full_name.strip().split())
        if len(clean_name) < 2:
            raise ValidationError("Full name must be at least 2 characters.")

        validate_password_strength(
            password,
            min_length=settings.AUTH_PASSWORD_MIN_LENGTH,
            email=normalized_email,
        )

        existing = UserRepository.get_by_email(db, normalized_email)
        if existing is not None:
            raise ConflictError(
                "An account with this email address already exists.",
                details={"code": "EMAIL_ALREADY_EXISTS"},
            )

        require_verification = settings.AUTH_REQUIRE_EMAIL_VERIFICATION
        now = _utc_now()
        user = User(
            email=normalized_email,
            full_name=clean_name,
            status=UserStatus.INACTIVE if require_verification else UserStatus.ACTIVE,
            password_hash=hash_password(password),
            password_changed_at=now,
            email_verified_at=None if require_verification else now,
            last_login_at=None if require_verification else now,
            failed_login_attempts=0,
        )
        db.add(user)
        try:
            db.flush()
        except IntegrityError as exc:
            db.rollback()
            raise ConflictError(
                "An account with this email address already exists.",
                details={"code": "EMAIL_ALREADY_EXISTS"},
            ) from exc

        delivery: EmailDeliveryResult | None = None
        session_bundle: tuple[AuthSession, str, str, int] | None = None

        if require_verification:
            _, raw_token = AuthService._issue_one_time_token(
                db,
                user_id=user.id,
                purpose=AuthTokenPurpose.ACTIVATION,
                ttl=timedelta(hours=settings.AUTH_ACTIVATION_TOKEN_HOURS),
            )
            db.commit()
            db.refresh(user)
            activate_url = f"{settings.AUTH_APP_BASE_URL.rstrip('/')}/activate#token={raw_token}"
            delivery = get_email_provider(settings).send_auth_email(
                recipient_email=user.email,
                purpose="activation",
                subject="Activate your Csvision account",
                body_text=(
                    f"Hello {user.full_name},\n\n"
                    f"Activate your account using this single-use link:\n{activate_url}\n\n"
                    f"This link expires in {settings.AUTH_ACTIVATION_TOKEN_HOURS} hours.\n"
                ),
            )
        else:
            session_bundle = AuthService._issue_session_tokens(
                db, settings, user, user_agent=user_agent, ip_address=ip_address
            )
            db.commit()
            db.refresh(user)

        logger.info(
            "User registered",
            extra={
                "user_id": str(user.id),
                "activated": not require_verification,
            },
        )
        return user, not require_verification, delivery, session_bundle

    @staticmethod
    def login(
        db: Session,
        settings: Settings,
        *,
        email: str,
        password: str,
        user_agent: str | None = None,
        ip_address: str | None = None,
    ) -> tuple[User, AuthSession, str, str, int]:
        normalized_email = email.strip().lower()
        user = UserRepository.get_by_email(db, normalized_email)
        now = _utc_now()

        if user is None:
            verify_password(password, None)
            logger.info("Login rejected", extra={"reason": "invalid_credentials"})
            raise UnauthorizedError("Invalid email or password.", code="INVALID_CREDENTIALS")

        locked_until = _as_utc(user.locked_until)
        if locked_until is not None and locked_until > now:
            logger.warning(
                "Login rejected due to temporary lockout",
                extra={"user_id": str(user.id), "reason": "account_locked"},
            )
            raise ForbiddenError(
                "Account is temporarily locked due to repeated failed sign-in attempts. "
                "Try again later or reset your password.",
                code="ACCOUNT_LOCKED",
            )

        is_valid, needs_rehash = verify_password(password, user.password_hash)
        if not is_valid:
            user.failed_login_attempts = int(user.failed_login_attempts or 0) + 1
            if user.failed_login_attempts >= settings.AUTH_MAX_FAILED_LOGINS:
                user.locked_until = now + timedelta(minutes=settings.AUTH_LOCKOUT_MINUTES)
            db.commit()
            logger.info(
                "Login rejected",
                extra={"user_id": str(user.id), "reason": "invalid_credentials"},
            )
            raise UnauthorizedError("Invalid email or password.", code="INVALID_CREDENTIALS")

        if user.status != UserStatus.ACTIVE or user.disabled_at is not None:
            logger.warning(
                "Login rejected for inactive or disabled account",
                extra={"user_id": str(user.id), "user_status": user.status.value},
            )
            raise ForbiddenError(
                "Your account is inactive or disabled. Contact your workspace administrator.",
                code="ACCOUNT_DISABLED",
            )

        user.failed_login_attempts = 0
        user.locked_until = None
        user.last_login_at = now
        if needs_rehash:
            user.password_hash = hash_password(password)

        session_row, access_token, raw_refresh, expires_in = AuthService._issue_session_tokens(
            db, settings, user, user_agent=user_agent, ip_address=ip_address
        )
        db.commit()
        db.refresh(user)
        logger.info(
            "User login succeeded",
            extra={"user_id": str(user.id), "session_id": str(session_row.id)},
        )
        return user, session_row, access_token, raw_refresh, expires_in

    @staticmethod
    def refresh_session(
        db: Session,
        settings: Settings,
        *,
        raw_refresh_token: str | None,
        user_agent: str | None = None,
        ip_address: str | None = None,
    ) -> tuple[User, AuthSession, str, str, int]:
        if not raw_refresh_token:
            raise UnauthorizedError("Refresh token is missing.", code="REFRESH_TOKEN_MISSING")

        now = _utc_now()
        token_hash = hash_token(raw_refresh_token)
        session_row = AuthRepository.get_session_by_refresh_hash(db, token_hash, for_update=True)
        if session_row is None:
            raise UnauthorizedError("Invalid refresh token.", code="INVALID_REFRESH_TOKEN")

        if session_row.revoked_at is not None:
            # Reuse of an already-rotated token compromises the entire token family.
            if session_row.revoked_reason == "rotated":
                AuthRepository.revoke_session_family(
                    db,
                    session_row.family_id,
                    revoked_at=now,
                    reason="reuse_detected",
                )
                db.commit()
                logger.warning(
                    "Refresh token reuse detected; revoked session family",
                    extra={
                        "user_id": str(session_row.user_id),
                        "family_id": str(session_row.family_id),
                    },
                )
                raise UnauthorizedError(
                    "Refresh token reuse detected. All sessions in this login chain were revoked.",
                    code="REFRESH_TOKEN_REUSED",
                )
            raise UnauthorizedError("Session has been revoked.", code="SESSION_REVOKED")

        expires_at = _as_utc(session_row.expires_at)
        if expires_at is None or expires_at <= now:
            session_row.revoked_at = now
            session_row.revoked_reason = "expired"
            db.commit()
            raise UnauthorizedError("Refresh token has expired.", code="REFRESH_TOKEN_EXPIRED")

        user = UserRepository.get_by_id(db, session_row.user_id)
        if user is None or user.status != UserStatus.ACTIVE or user.disabled_at is not None:
            AuthRepository.revoke_all_user_sessions(
                db, session_row.user_id, revoked_at=now, reason="account_disabled"
            )
            db.commit()
            raise ForbiddenError("Account is inactive or disabled.", code="ACCOUNT_DISABLED")

        # Rotate atomically: revoke old token and issue successor in the same family.
        new_session, access_token, new_raw_refresh, expires_in = AuthService._issue_session_tokens(
            db,
            settings,
            user,
            family_id=session_row.family_id,
            user_agent=user_agent or session_row.user_agent,
            ip_address=ip_address or session_row.ip_address,
        )
        session_row.revoked_at = now
        session_row.revoked_reason = "rotated"
        session_row.replaced_by_session_id = new_session.id
        session_row.last_used_at = now
        db.commit()
        db.refresh(user)
        return user, new_session, access_token, new_raw_refresh, expires_in

    @staticmethod
    def logout(
        db: Session,
        *,
        raw_refresh_token: str | None = None,
        session_id: uuid.UUID | None = None,
    ) -> int:
        now = _utc_now()
        revoked = 0
        if raw_refresh_token:
            session_row = AuthRepository.get_session_by_refresh_hash(
                db, hash_token(raw_refresh_token), for_update=True
            )
            if session_row is not None and session_row.revoked_at is None:
                session_row.revoked_at = now
                session_row.revoked_reason = "logout"
                revoked += 1
        if session_id is not None:
            session_row = AuthRepository.get_session_by_id(db, session_id, for_update=True)
            if session_row is not None and session_row.revoked_at is None:
                session_row.revoked_at = now
                session_row.revoked_reason = "logout"
                revoked += 1
        db.commit()
        return revoked

    @staticmethod
    def logout_all(db: Session, *, user_id: uuid.UUID) -> int:
        revoked = AuthRepository.revoke_all_user_sessions(
            db, user_id, revoked_at=_utc_now(), reason="logout_all"
        )
        db.commit()
        logger.info(
            "Revoked all user sessions",
            extra={"user_id": str(user_id), "revoked_count": revoked},
        )
        return revoked

    @staticmethod
    def resolve_actor_from_access_token(
        db: Session,
        settings: Settings,
        access_token: str,
    ) -> ActorIdentity:
        """Validate bearer access token AND verify live server session & active user."""
        payload = decode_access_token(settings, access_token)
        try:
            user_id = uuid.UUID(str(payload["sub"]))
            session_id = uuid.UUID(str(payload["sid"]))
        except (ValueError, KeyError) as exc:
            raise UnauthorizedError("Invalid token subject claims.", code="INVALID_TOKEN") from exc

        session_row = AuthRepository.get_session_by_id(db, session_id)
        if session_row is None or session_row.user_id != user_id:
            raise UnauthorizedError("Session is no longer valid.", code="SESSION_REVOKED")
        if session_row.revoked_at is not None:
            raise UnauthorizedError("Session has been revoked.", code="SESSION_REVOKED")
        expires_at = _as_utc(session_row.expires_at)
        if expires_at is None or expires_at <= _utc_now():
            raise UnauthorizedError("Session has expired.", code="SESSION_EXPIRED")

        user = UserRepository.get_by_id(db, user_id)
        if user is None:
            raise UnauthorizedError("User account not found.", code="INVALID_TOKEN")
        if user.status != UserStatus.ACTIVE or user.disabled_at is not None:
            raise ForbiddenError("Account is inactive or disabled.", code="ACCOUNT_DISABLED")

        return ActorIdentity(
            user_id=user.id,
            email=user.email,
            full_name=user.full_name,
            status=user.status,
            auth_mode="jwt",
            session_id=session_row.id,
        )

    @staticmethod
    def activate_account(db: Session, *, raw_token: str) -> User:
        now = _utc_now()
        token_row = AuthRepository.get_one_time_token_by_hash(
            db, hash_token(raw_token), purpose=AuthTokenPurpose.ACTIVATION, for_update=True
        )
        if token_row is None:
            raise ValidationError("Invalid activation token.", details={"code": "INVALID_TOKEN"})
        if token_row.consumed_at is not None:
            raise ValidationError(
                "Activation token has already been used.", details={"code": "TOKEN_ALREADY_USED"}
            )
        expires_at = _as_utc(token_row.expires_at)
        if expires_at is None or expires_at <= now:
            raise ValidationError(
                "Activation token has expired.", details={"code": "TOKEN_EXPIRED"}
            )

        if not AuthRepository.consume_one_time_token_atomic(db, token_row.id, consumed_at=now):
            db.rollback()
            raise ValidationError(
                "Activation token has already been used.", details={"code": "TOKEN_ALREADY_USED"}
            )

        user = UserRepository.get_by_id(db, token_row.user_id)
        if user is None:
            db.rollback()
            raise NotFoundError("Account not found.")
        if user.disabled_at is not None or user.status == UserStatus.SUSPENDED:
            db.rollback()
            raise ForbiddenError("Account has been disabled.", code="ACCOUNT_DISABLED")

        user.status = UserStatus.ACTIVE
        user.email_verified_at = now
        db.commit()
        db.refresh(user)
        return user

    @staticmethod
    def create_invitation(
        db: Session,
        settings: Settings,
        actor: ActorIdentity | None,
        *,
        workspace_id: uuid.UUID,
        email: str,
        full_name: str,
        workspace_role: WorkspaceRole = WorkspaceRole.MEMBER,
        bypass_permission_for_cli: bool = False,
    ) -> tuple[AuthOneTimeToken, User, EmailDeliveryResult, str]:
        if not bypass_permission_for_cli:
            if actor is None:
                raise UnauthorizedError(
                    "Authentication is required.", code="AUTHENTICATION_REQUIRED"
                )
            resolve_workspace_access(
                db,
                actor,
                workspace_id,
                permission=WorkspacePermission.MANAGE_WORKSPACE_MEMBERS,
            )

        workspace = WorkspaceRepository.get_by_id(db, workspace_id)
        if workspace is None:
            raise NotFoundError("Workspace not found.")

        normalized_email = email.strip().lower()
        clean_name = " ".join(full_name.strip().split())
        user = UserRepository.get_by_email(db, normalized_email)
        if user is None:
            user = UserRepository.create(
                db,
                email=normalized_email,
                full_name=clean_name,
                status=UserStatus.INACTIVE,
            )
        elif user.status == UserStatus.SUSPENDED or user.disabled_at is not None:
            raise ConflictError("Cannot invite a suspended/disabled user account.")

        membership = WorkspaceRepository.get_membership(db, workspace_id, user.id)
        if membership is None:
            db.add(
                WorkspaceMembership(
                    workspace_id=workspace_id,
                    user_id=user.id,
                    workspace_role=workspace_role,
                    status=MembershipStatus.ACTIVE,
                )
            )
            db.flush()

        token_row, raw_token = AuthService._issue_one_time_token(
            db,
            user_id=user.id,
            purpose=AuthTokenPurpose.INVITATION,
            ttl=timedelta(hours=settings.AUTH_INVITATION_TOKEN_HOURS),
            workspace_id=workspace_id,
            created_by=actor.user_id if actor else None,
        )
        db.commit()
        db.refresh(user)
        db.refresh(token_row)

        invite_url = f"{settings.AUTH_APP_BASE_URL.rstrip('/')}/accept-invitation#token={raw_token}"
        delivery = get_email_provider(settings).send_auth_email(
            recipient_email=user.email,
            purpose="invitation",
            subject=f"You're invited to join {workspace.name}",
            body_text=(
                f"Hello {user.full_name},\n\n"
                f"You have been invited to join {workspace.name} on Csvision.\n"
                f"Accept your invitation and set your password here:\n{invite_url}\n\n"
                f"This single-use link expires in {settings.AUTH_INVITATION_TOKEN_HOURS} hours.\n"
            ),
        )
        logger.info(
            "Employee invitation created",
            extra={
                "workspace_id": str(workspace_id),
                "invited_user_id": str(user.id),
                "email_sent": delivery.sent,
            },
        )
        return token_row, user, delivery, raw_token

    @staticmethod
    def accept_invitation(
        db: Session,
        settings: Settings,
        *,
        raw_token: str,
        password: str,
        full_name: str | None = None,
        user_agent: str | None = None,
        ip_address: str | None = None,
    ) -> tuple[User, AuthSession, str, str, int]:
        now = _utc_now()
        token_row = AuthRepository.get_one_time_token_by_hash(
            db, hash_token(raw_token), purpose=AuthTokenPurpose.INVITATION, for_update=True
        )
        if token_row is None:
            raise ValidationError("Invalid invitation token.", details={"code": "INVALID_TOKEN"})
        if token_row.consumed_at is not None:
            raise ValidationError(
                "Invitation token has already been used.", details={"code": "TOKEN_ALREADY_USED"}
            )
        expires_at = _as_utc(token_row.expires_at)
        if expires_at is None or expires_at <= now:
            raise ValidationError(
                "Invitation token has expired.", details={"code": "TOKEN_EXPIRED"}
            )

        user = UserRepository.get_by_id(db, token_row.user_id)
        if user is None:
            raise NotFoundError("Invited user record not found.")
        if user.status == UserStatus.SUSPENDED or user.disabled_at is not None:
            raise ForbiddenError("Account has been disabled.", code="ACCOUNT_DISABLED")

        validate_password_strength(
            password, min_length=settings.AUTH_PASSWORD_MIN_LENGTH, email=user.email
        )

        if not AuthRepository.consume_one_time_token_atomic(db, token_row.id, consumed_at=now):
            db.rollback()
            raise ValidationError(
                "Invitation token has already been used.", details={"code": "TOKEN_ALREADY_USED"}
            )

        if full_name and full_name.strip():
            user.full_name = " ".join(full_name.strip().split())
        user.password_hash = hash_password(password)
        user.password_changed_at = now
        user.email_verified_at = now
        user.status = UserStatus.ACTIVE
        user.failed_login_attempts = 0
        user.locked_until = None
        user.last_login_at = now

        session_row, access_token, raw_refresh, expires_in = AuthService._issue_session_tokens(
            db, settings, user, user_agent=user_agent, ip_address=ip_address
        )
        db.commit()
        db.refresh(user)
        logger.info(
            "Invitation accepted",
            extra={"user_id": str(user.id), "workspace_id": str(token_row.workspace_id or "")},
        )
        return user, session_row, access_token, raw_refresh, expires_in

    @staticmethod
    def request_password_reset(
        db: Session,
        settings: Settings,
        *,
        email: str,
    ) -> EmailDeliveryResult:
        normalized_email = email.strip().lower()
        user = UserRepository.get_by_email(db, normalized_email)
        provider = get_email_provider(settings)

        if user is None or user.status != UserStatus.ACTIVE or user.disabled_at is not None:
            # Anti-enumeration: never disclose whether the account exists or is disabled.
            if settings.AUTH_EMAIL_PROVIDER == "none":
                return EmailDeliveryResult(
                    sent=False,
                    provider="none",
                    detail=(
                        "No email provider is configured (AUTH_EMAIL_PROVIDER=none). "
                        "Configure SMTP settings to deliver password reset emails."
                    ),
                )
            return EmailDeliveryResult(
                sent=True,
                provider=settings.AUTH_EMAIL_PROVIDER,
                detail="If an eligible account exists, a password reset email has been queued.",
            )

        _, raw_token = AuthService._issue_one_time_token(
            db,
            user_id=user.id,
            purpose=AuthTokenPurpose.PASSWORD_RESET,
            ttl=timedelta(minutes=settings.AUTH_PASSWORD_RESET_MINUTES),
        )
        db.commit()

        reset_url = f"{settings.AUTH_APP_BASE_URL.rstrip('/')}/reset-password#token={raw_token}"
        delivery = provider.send_auth_email(
            recipient_email=user.email,
            purpose="password_reset",
            subject="Reset your Csvision password",
            body_text=(
                f"Hello {user.full_name},\n\n"
                f"Use this single-use link to reset your password:\n{reset_url}\n\n"
                f"This link expires in {settings.AUTH_PASSWORD_RESET_MINUTES} minutes.\n"
                "If you did not request this, you can safely ignore this message.\n"
            ),
        )
        return delivery

    @staticmethod
    def confirm_password_reset(
        db: Session,
        settings: Settings,
        *,
        raw_token: str,
        new_password: str,
    ) -> int:
        now = _utc_now()
        token_row = AuthRepository.get_one_time_token_by_hash(
            db, hash_token(raw_token), purpose=AuthTokenPurpose.PASSWORD_RESET, for_update=True
        )
        if token_row is None:
            raise ValidationError(
                "Invalid password reset token.", details={"code": "INVALID_TOKEN"}
            )
        if token_row.consumed_at is not None:
            raise ValidationError(
                "Password reset token has already been used.",
                details={"code": "TOKEN_ALREADY_USED"},
            )
        expires_at = _as_utc(token_row.expires_at)
        if expires_at is None or expires_at <= now:
            raise ValidationError(
                "Password reset token has expired.", details={"code": "TOKEN_EXPIRED"}
            )

        user = UserRepository.get_by_id(db, token_row.user_id)
        if user is None or user.status == UserStatus.SUSPENDED or user.disabled_at is not None:
            raise ForbiddenError("Account is disabled.", code="ACCOUNT_DISABLED")

        validate_password_strength(
            new_password, min_length=settings.AUTH_PASSWORD_MIN_LENGTH, email=user.email
        )

        if not AuthRepository.consume_one_time_token_atomic(db, token_row.id, consumed_at=now):
            db.rollback()
            raise ValidationError(
                "Password reset token has already been used.",
                details={"code": "TOKEN_ALREADY_USED"},
            )

        user.password_hash = hash_password(new_password)
        user.password_changed_at = now
        user.failed_login_attempts = 0
        user.locked_until = None
        if user.status == UserStatus.INACTIVE and user.disabled_at is None:
            user.status = UserStatus.ACTIVE
            user.email_verified_at = user.email_verified_at or now

        revoked = AuthRepository.revoke_all_user_sessions(
            db, user.id, revoked_at=now, reason="password_reset"
        )
        db.commit()
        logger.info(
            "Password reset completed; invalidated existing sessions",
            extra={"user_id": str(user.id), "revoked_sessions": revoked},
        )
        return revoked

    @staticmethod
    def change_password(
        db: Session,
        settings: Settings,
        actor: ActorIdentity,
        *,
        current_password: str,
        new_password: str,
    ) -> int:
        user = UserRepository.get_by_id(db, actor.user_id)
        if user is None or user.status != UserStatus.ACTIVE or user.disabled_at is not None:
            raise ForbiddenError("Account is inactive or disabled.", code="ACCOUNT_DISABLED")
        valid, _ = verify_password(current_password, user.password_hash)
        if not valid:
            raise UnauthorizedError("Current password is incorrect.", code="INVALID_CREDENTIALS")
        validate_password_strength(
            new_password, min_length=settings.AUTH_PASSWORD_MIN_LENGTH, email=user.email
        )
        now = _utc_now()
        user.password_hash = hash_password(new_password)
        user.password_changed_at = now
        revoked = AuthRepository.revoke_all_user_sessions(
            db,
            user.id,
            revoked_at=now,
            reason="password_changed",
            exclude_session_id=actor.session_id,
        )
        db.commit()
        return revoked

    @staticmethod
    def bootstrap_owner_or_set_password(
        db: Session,
        settings: Settings,
        *,
        email: str,
        full_name: str,
        password: str,
    ) -> User:
        """CLI helper: set password on an existing legacy owner or create an active user."""
        normalized_email = email.strip().lower()
        validate_password_strength(
            password, min_length=settings.AUTH_PASSWORD_MIN_LENGTH, email=normalized_email
        )
        now = _utc_now()
        user = UserRepository.get_by_email(db, normalized_email)
        if user is None:
            user = User(
                email=normalized_email,
                full_name=" ".join(full_name.strip().split()),
                status=UserStatus.ACTIVE,
                password_hash=hash_password(password),
                password_changed_at=now,
                email_verified_at=now,
            )
            db.add(user)
        else:
            user.password_hash = hash_password(password)
            user.password_changed_at = now
            user.email_verified_at = user.email_verified_at or now
            user.status = UserStatus.ACTIVE
            user.disabled_at = None
            user.failed_login_attempts = 0
            user.locked_until = None
            AuthRepository.revoke_all_user_sessions(
                db, user.id, revoked_at=now, reason="password_reset"
            )
        db.commit()
        db.refresh(user)
        return user
