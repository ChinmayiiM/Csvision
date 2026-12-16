"""Email delivery abstraction for verification, employee invitations, and password reset."""

from __future__ import annotations

import logging
import smtplib
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Protocol

from app.core.config import Settings

logger = logging.getLogger("app.email")


@dataclass(frozen=True, slots=True)
class EmailDeliveryResult:
    """Honest delivery status returned to services/callers without leaking tokens."""

    sent: bool
    provider: str
    detail: str

    def to_dict(self) -> dict[str, object]:
        return {
            "sent": self.sent,
            "provider": self.provider,
            "detail": self.detail,
        }


class EmailDeliveryProvider(Protocol):
    def send_auth_email(
        self,
        *,
        recipient_email: str,
        purpose: str,
        subject: str,
        body_text: str,
    ) -> EmailDeliveryResult: ...


class NullEmailProvider:
    """Default safe provider when no SMTP/mail backend is configured."""

    def send_auth_email(
        self,
        *,
        recipient_email: str,  # noqa: ARG002
        purpose: str,
        subject: str,  # noqa: ARG002
        body_text: str,  # noqa: ARG002
    ) -> EmailDeliveryResult:
        # Never log recipient emails, tokens, or reset/invitation URLs.
        logger.info(
            "Authentication email skipped because no mail provider is configured",
            extra={"email_purpose": purpose, "email_provider": "none", "delivered": False},
        )
        return EmailDeliveryResult(
            sent=False,
            provider="none",
            detail=(
                "No email provider is configured (AUTH_EMAIL_PROVIDER=none). "
                "Configure SMTP settings to deliver authentication emails."
            ),
        )


class SmtpEmailProvider:
    """Minimal standard-library SMTP sender supporting STARTTLS and optional auth."""

    def __init__(self, settings: Settings) -> None:
        self._host = settings.SMTP_HOST or ""
        self._port = settings.SMTP_PORT
        self._username = settings.SMTP_USERNAME
        self._password = settings.SMTP_PASSWORD
        self._from_email = settings.SMTP_FROM_EMAIL or ""
        self._use_tls = settings.SMTP_USE_TLS

    def send_auth_email(
        self,
        *,
        recipient_email: str,
        purpose: str,
        subject: str,
        body_text: str,
    ) -> EmailDeliveryResult:
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = self._from_email
        msg["To"] = recipient_email
        msg.set_content(body_text)
        try:
            with smtplib.SMTP(self._host, self._port, timeout=15) as smtp:
                if self._use_tls:
                    smtp.starttls()
                if self._username and self._password:
                    smtp.login(self._username, self._password)
                smtp.send_message(msg)
            logger.info(
                "Authentication email delivered via SMTP",
                extra={"email_purpose": purpose, "email_provider": "smtp", "delivered": True},
            )
            return EmailDeliveryResult(
                sent=True,
                provider="smtp",
                detail="Authentication email accepted by SMTP relay.",
            )
        except Exception as exc:
            logger.error(
                "Authentication email delivery failed",
                extra={
                    "email_purpose": purpose,
                    "email_provider": "smtp",
                    "delivered": False,
                    "exception_class": type(exc).__name__,
                },
            )
            return EmailDeliveryResult(
                sent=False,
                provider="smtp",
                detail="SMTP delivery failed; inspect backend mail relay logs.",
            )


def get_email_provider(settings: Settings) -> EmailDeliveryProvider:
    """Construct the configured email delivery backend."""
    if settings.AUTH_EMAIL_PROVIDER == "smtp":
        return SmtpEmailProvider(settings)
    return NullEmailProvider()
