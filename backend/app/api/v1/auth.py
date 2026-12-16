"""API v1 endpoints for registration, login, session rotation, invitations, & recovery."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_app_settings, get_current_actor, get_db
from app.core.config import Settings
from app.schemas.auth import (
    ActivateAccountRequest,
    AuthenticatedUserDTO,
    AuthMeResponse,
    AuthMessageResponse,
    AuthSessionResponse,
    AuthStatusResponse,
    ChangePasswordRequest,
    EmailDeliveryStatusDTO,
    InvitationAcceptRequest,
    InvitationCreateRequest,
    InvitationCreateResponse,
    LoginRequest,
    PasswordResetConfirmRequest,
    PasswordResetRequest,
    PasswordResetRequestResponse,
    RefreshRequest,
    RegisterRequest,
    RegisterResponse,
)
from app.services.auth_service import AuthService
from app.services.permission_service import ActorIdentity

router = APIRouter(prefix="/auth", tags=["Authentication"])


def _set_refresh_cookie(response: Response, settings: Settings, raw_refresh: str) -> None:
    response.set_cookie(
        key=settings.AUTH_REFRESH_COOKIE_NAME,
        value=raw_refresh,
        httponly=True,
        secure=settings.AUTH_COOKIE_SECURE,
        samesite=settings.AUTH_COOKIE_SAMESITE,
        max_age=settings.AUTH_REFRESH_TOKEN_DAYS * 86_400,
        path=f"{settings.API_V1_PREFIX}/auth",
    )


def _clear_refresh_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        key=settings.AUTH_REFRESH_COOKIE_NAME,
        httponly=True,
        secure=settings.AUTH_COOKIE_SECURE,
        samesite=settings.AUTH_COOKIE_SAMESITE,
        path=f"{settings.API_V1_PREFIX}/auth",
    )


@router.get(
    "/status",
    response_model=AuthStatusResponse,
    summary="Inspect non-sensitive authentication configuration flags",
)
def auth_status(
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
) -> AuthStatusResponse:
    return AuthStatusResponse(**AuthService.get_auth_status(db, settings))


@router.post(
    "/register",
    response_model=RegisterResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new employee account",
)
def register_account(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
) -> RegisterResponse:
    user, activated, delivery, session_bundle = AuthService.register(
        db,
        settings,
        full_name=payload.full_name,
        email=payload.email,
        password=payload.password,
        user_agent=request.headers.get("user-agent"),
        ip_address=request.client.host if request.client else None,
    )
    session_dto: AuthSessionResponse | None = None
    if session_bundle is not None:
        session_row, access_token, raw_refresh, expires_in = session_bundle
        _set_refresh_cookie(response, settings, raw_refresh)
        session_dto = AuthSessionResponse(
            access_token=access_token,
            expires_in=expires_in,
            session_id=session_row.id,
            user=AuthenticatedUserDTO.model_validate(user),
        )
    return RegisterResponse(
        account_activated=activated,
        email_delivery=EmailDeliveryStatusDTO(**delivery.to_dict()) if delivery else None,
        session=session_dto,
        user=AuthenticatedUserDTO.model_validate(user),
    )


@router.post(
    "/activate",
    response_model=AuthMessageResponse,
    summary="Activate a newly registered account with a single-use token",
)
def activate_account(
    payload: ActivateAccountRequest,
    db: Session = Depends(get_db),
) -> AuthMessageResponse:
    AuthService.activate_account(db, raw_token=payload.token)
    return AuthMessageResponse(message="Account activated successfully. You may now sign in.")


@router.post(
    "/login",
    response_model=AuthSessionResponse,
    summary="Authenticate with email and password",
)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
) -> AuthSessionResponse:
    user, session_row, access_token, raw_refresh, expires_in = AuthService.login(
        db,
        settings,
        email=payload.email,
        password=payload.password,
        user_agent=request.headers.get("user-agent"),
        ip_address=request.client.host if request.client else None,
    )
    _set_refresh_cookie(response, settings, raw_refresh)
    return AuthSessionResponse(
        access_token=access_token,
        expires_in=expires_in,
        session_id=session_row.id,
        user=AuthenticatedUserDTO.model_validate(user),
    )


@router.post(
    "/refresh",
    response_model=AuthSessionResponse,
    summary="Rotate refresh token and issue a fresh short-lived access token",
)
def refresh(
    request: Request,
    response: Response,
    payload: RefreshRequest | None = None,
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
) -> AuthSessionResponse:
    explicit_token = payload.refresh_token if payload is not None else None
    raw_refresh = explicit_token or request.cookies.get(settings.AUTH_REFRESH_COOKIE_NAME)
    try:
        user, session_row, access_token, new_raw_refresh, expires_in = AuthService.refresh_session(
            db,
            settings,
            raw_refresh_token=raw_refresh,
            user_agent=request.headers.get("user-agent"),
            ip_address=request.client.host if request.client else None,
        )
    except Exception:
        _clear_refresh_cookie(response, settings)
        raise

    _set_refresh_cookie(response, settings, new_raw_refresh)
    return AuthSessionResponse(
        access_token=access_token,
        expires_in=expires_in,
        session_id=session_row.id,
        user=AuthenticatedUserDTO.model_validate(user),
    )


@router.post(
    "/logout",
    response_model=AuthMessageResponse,
    summary="Revoke the current session and clear refresh cookie",
)
def logout(
    request: Request,
    response: Response,
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
) -> AuthMessageResponse:
    raw_refresh = request.cookies.get(settings.AUTH_REFRESH_COOKIE_NAME)
    session_id = None
    auth_header = request.headers.get("authorization") or ""
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        try:
            actor = AuthService.resolve_actor_from_access_token(db, settings, token)
            session_id = actor.session_id
        except Exception:
            session_id = None
    revoked = AuthService.logout(db, raw_refresh_token=raw_refresh, session_id=session_id)
    _clear_refresh_cookie(response, settings)
    return AuthMessageResponse(message="Signed out successfully.", revoked_sessions=revoked)


@router.post(
    "/logout-all",
    response_model=AuthMessageResponse,
    summary="Revoke all active sessions for the authenticated user",
)
def logout_all(
    response: Response,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
) -> AuthMessageResponse:
    revoked = AuthService.logout_all(db, user_id=actor.user_id)
    _clear_refresh_cookie(response, settings)
    return AuthMessageResponse(
        message="All active sessions have been revoked.", revoked_sessions=revoked
    )


@router.get(
    "/me",
    response_model=AuthMeResponse,
    summary="Return the currently authenticated employee identity",
)
def get_me(
    actor: ActorIdentity = Depends(get_current_actor),
    db: Session = Depends(get_db),
) -> AuthMeResponse:
    from app.repositories.user_repository import UserRepository

    user = UserRepository.get_by_id(db, actor.user_id)
    return AuthMeResponse(
        user=AuthenticatedUserDTO.model_validate(user),
        session_id=actor.session_id,
        auth_mode=actor.auth_mode,
    )


@router.post(
    "/invitations",
    response_model=InvitationCreateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Invite an employee to a workspace (Workspace OWNER only)",
)
def create_invitation(
    payload: InvitationCreateRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
) -> InvitationCreateResponse:
    token_row, user, delivery, _raw_token = AuthService.create_invitation(
        db,
        settings,
        actor,
        workspace_id=payload.workspace_id,
        email=payload.email,
        full_name=payload.full_name,
        workspace_role=payload.workspace_role,
    )
    return InvitationCreateResponse(
        invitation_id=token_row.id,
        user_id=user.id,
        workspace_id=payload.workspace_id,
        email=user.email,
        workspace_role=payload.workspace_role,
        expires_at=token_row.expires_at,
        email_delivery=EmailDeliveryStatusDTO(**delivery.to_dict()),
    )


@router.post(
    "/invitations/accept",
    response_model=AuthSessionResponse,
    summary="Accept an employee invitation, set password, and start session",
)
def accept_invitation(
    payload: InvitationAcceptRequest,
    request: Request,
    response: Response,
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
) -> AuthSessionResponse:
    user, session_row, access_token, raw_refresh, expires_in = AuthService.accept_invitation(
        db,
        settings,
        raw_token=payload.token,
        password=payload.password,
        full_name=payload.full_name,
        user_agent=request.headers.get("user-agent"),
        ip_address=request.client.host if request.client else None,
    )
    _set_refresh_cookie(response, settings, raw_refresh)
    return AuthSessionResponse(
        access_token=access_token,
        expires_in=expires_in,
        session_id=session_row.id,
        user=AuthenticatedUserDTO.model_validate(user),
    )


@router.post(
    "/password-reset/request",
    response_model=PasswordResetRequestResponse,
    summary="Request a single-use expiring password reset token",
)
def request_password_reset(
    payload: PasswordResetRequest,
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
) -> PasswordResetRequestResponse:
    delivery = AuthService.request_password_reset(db, settings, email=payload.email)
    message = (
        "If an eligible account exists, a password reset link has been sent."
        if delivery.sent
        else "Password reset could not be emailed because no email provider is configured."
    )
    return PasswordResetRequestResponse(
        message=message,
        email_delivery=EmailDeliveryStatusDTO(**delivery.to_dict()),
    )


@router.post(
    "/password-reset/confirm",
    response_model=AuthMessageResponse,
    summary="Reset password with single-use token and revoke all existing sessions",
)
def confirm_password_reset(
    payload: PasswordResetConfirmRequest,
    response: Response,
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
) -> AuthMessageResponse:
    revoked = AuthService.confirm_password_reset(
        db, settings, raw_token=payload.token, new_password=payload.new_password
    )
    _clear_refresh_cookie(response, settings)
    return AuthMessageResponse(
        message="Password reset successfully. Existing sessions were revoked; please sign in.",
        revoked_sessions=revoked,
    )


@router.post(
    "/change-password",
    response_model=AuthMessageResponse,
    summary="Change password for the currently authenticated user",
)
def change_password(
    payload: ChangePasswordRequest,
    actor: ActorIdentity = Depends(get_current_actor),
    settings: Settings = Depends(get_app_settings),
    db: Session = Depends(get_db),
) -> AuthMessageResponse:
    revoked = AuthService.change_password(
        db,
        settings,
        actor,
        current_password=payload.current_password,
        new_password=payload.new_password,
    )
    return AuthMessageResponse(
        message="Password updated successfully.",
        revoked_sessions=revoked,
    )
