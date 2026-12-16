"""CLI commands for safe owner bootstrap, employee invitations, and account status."""

from __future__ import annotations

import argparse
import getpass
import uuid
from datetime import UTC, datetime

from app.core.config import get_settings
from app.db.session import create_db_engine, get_session_factory
from app.models.enums import UserStatus, WorkspaceRole
from app.repositories.auth_repository import AuthRepository
from app.repositories.user_repository import UserRepository
from app.services.auth_service import AuthService


def _read_password(prompt: str = "Password: ") -> str:
    first = getpass.getpass(prompt)
    second = getpass.getpass("Confirm password: ")
    if first != second:
        raise SystemExit("Passwords do not match.")
    return first


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Authentication administration CLI.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_boot = sub.add_parser(
        "bootstrap-owner",
        help="Create or set credentials for an existing workspace owner / user account.",
    )
    p_boot.add_argument("--email", required=True)
    p_boot.add_argument("--full-name", default="Workspace Owner")
    p_boot.add_argument("--password", default=None, help="Omit to enter securely via prompt.")

    p_inv = sub.add_parser(
        "create-invite",
        help="Generate a workspace employee invitation (prints URL once if no SMTP relay).",
    )
    p_inv.add_argument("--workspace-id", required=True)
    p_inv.add_argument("--email", required=True)
    p_inv.add_argument("--full-name", required=True)
    p_inv.add_argument("--role", choices=["OWNER", "MEMBER"], default="MEMBER")

    p_stat = sub.add_parser("set-status", help="Activate or disable (suspend) a user account.")
    p_stat.add_argument("--email", required=True)
    p_stat.add_argument("--status", choices=["active", "inactive", "suspended"], required=True)

    args = parser.parse_args(argv)
    settings = get_settings()
    engine = create_db_engine(settings)
    factory = get_session_factory(engine)
    try:
        with factory() as db:
            if args.command == "bootstrap-owner":
                pw = args.password if args.password is not None else _read_password()
                user = AuthService.bootstrap_owner_or_set_password(
                    db,
                    settings,
                    email=args.email,
                    full_name=args.full_name,
                    password=pw,
                )
                print(f"OWNER_BOOTSTRAPPED user_id={user.id} email={user.email}")
                return 0

            if args.command == "create-invite":
                token_row, user, delivery, raw_token = AuthService.create_invitation(
                    db,
                    settings,
                    actor=None,
                    workspace_id=uuid.UUID(args.workspace_id),
                    email=args.email,
                    full_name=args.full_name,
                    workspace_role=WorkspaceRole(args.role),
                    bypass_permission_for_cli=True,
                )
                print(
                    f"INVITATION_CREATED invitation_id={token_row.id} user_id={user.id} "
                    f"email_sent={delivery.sent}"
                )
                if not delivery.sent:
                    url = (
                        f"{settings.AUTH_APP_BASE_URL.rstrip('/')}"
                        f"/accept-invitation#token={raw_token}"
                    )
                    print(f"ONE_TIME_INVITE_URL={url}")
                return 0

            if args.command == "set-status":
                user = UserRepository.get_by_email(db, args.email)
                if user is None:
                    raise SystemExit("User not found.")
                new_status = UserStatus(args.status)
                user.status = new_status
                if new_status == UserStatus.SUSPENDED:
                    user.disabled_at = datetime.now(UTC)
                    AuthRepository.revoke_all_user_sessions(
                        db, user.id, revoked_at=datetime.now(UTC), reason="account_disabled"
                    )
                elif new_status == UserStatus.ACTIVE:
                    user.disabled_at = None
                db.commit()
                print(f"USER_STATUS_UPDATED email={user.email} status={user.status.value}")
                return 0
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
