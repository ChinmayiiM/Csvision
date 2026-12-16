"""Cryptographic helpers for Argon2id password hashing, password policy, & JWT tokens."""

from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import Settings
from app.core.exceptions import ConfigurationError, UnauthorizedError, ValidationError

_hasher = PasswordHasher(time_cost=2, memory_cost=65_536, parallelism=2)
# Precomputed valid Argon2id hash used to equalize login timing when email does not exist.
_DUMMY_HASH = _hasher.hash("dummy-timing-equalizer-!9Aa")

_UPPER_RE = re.compile(r"[A-Z]")
_LOWER_RE = re.compile(r"[a-z]")
_DIGIT_RE = re.compile(r"[0-9]")
_SPECIAL_RE = re.compile(r"[^A-Za-z0-9\s]")
_WEAK_SECRET_MARKERS = ("replace_with", "changeme", "change-me", "secret-key", "your-secret")


def validate_password_strength(
    password: str,
    *,
    min_length: int = 10,
    email: str | None = None,
) -> str:
    """Enforce strong password rules without printing or echoing the password."""
    issues: list[str] = []
    if len(password) < min_length:
        issues.append(f"at least {min_length} characters")
    if len(password) > 128:
        issues.append("at most 128 characters")
    if not _UPPER_RE.search(password):
        issues.append("an uppercase letter")
    if not _LOWER_RE.search(password):
        issues.append("a lowercase letter")
    if not _DIGIT_RE.search(password):
        issues.append("a number")
    if not _SPECIAL_RE.search(password):
        issues.append("a special character")
    if password.strip() != password or not password.strip():
        issues.append("no leading or trailing whitespace")
    if email:
        local_part = email.strip().lower().split("@", 1)[0]
        if len(local_part) >= 4 and local_part in password.lower():
            issues.append("cannot contain your email username")
    if issues:
        raise ValidationError(
            "Password must meet complexity requirements: " + ", ".join(issues) + ".",
            details={"code": "WEAK_PASSWORD"},
        )
    return password


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str | None) -> tuple[bool, bool]:
    """Verify password against Argon2id hash. Returns `(is_valid, needs_rehash)`."""
    if not password_hash:
        try:
            _hasher.verify(_DUMMY_HASH, plain_password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            pass
        return False, False
    try:
        valid = _hasher.verify(password_hash, plain_password)
        return valid, _hasher.check_needs_rehash(password_hash)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False, False


def generate_opaque_token(num_bytes: int = 48) -> str:
    """Generate a URL-safe cryptographically random token."""
    return secrets.token_urlsafe(num_bytes)


def hash_token(raw_token: str) -> str:
    """Return the SHA-256 hex digest of an opaque token for safe database storage."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def require_signing_secret(settings: Settings) -> str:
    """Validate JWT signing secret before issuing or verifying tokens."""
    secret = (settings.AUTH_JWT_SECRET_KEY or "").strip()
    if len(secret) < 32 or any(marker in secret.lower() for marker in _WEAK_SECRET_MARKERS):
        raise ConfigurationError(
            "AUTH_JWT_SECRET_KEY must be configured with a strong secret of at least 32 characters."
        )
    return secret


def create_access_token(
    settings: Settings,
    *,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    email: str,
) -> tuple[str, int]:
    """Issue a short-lived signed JWT access token bound to a server session ID."""
    secret = require_signing_secret(settings)
    now = datetime.now(UTC)
    expires_delta = timedelta(minutes=settings.AUTH_ACCESS_TOKEN_MINUTES)
    exp = now + expires_delta
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "sid": str(session_id),
        "jti": str(uuid.uuid4()),
        "email": email,
        "type": "access",
        "iss": settings.AUTH_JWT_ISSUER,
        "aud": settings.AUTH_JWT_AUDIENCE,
        "iat": int(now.timestamp()),
        "nbf": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    token = jwt.encode(payload, secret, algorithm=settings.AUTH_JWT_ALGORITHM)
    return token, int(expires_delta.total_seconds())


def decode_access_token(settings: Settings, token: str) -> dict[str, Any]:
    """Validate JWT signature, issuer, audience, expiry, and required claims."""
    secret = require_signing_secret(settings)
    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=[settings.AUTH_JWT_ALGORITHM],
            issuer=settings.AUTH_JWT_ISSUER,
            audience=settings.AUTH_JWT_AUDIENCE,
            options={"require": ["sub", "sid", "jti", "exp", "iat", "iss", "aud", "type"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise UnauthorizedError("Access token has expired.", code="TOKEN_EXPIRED") from exc
    except jwt.InvalidTokenError as exc:
        raise UnauthorizedError("Invalid access token.", code="INVALID_TOKEN") from exc

    if payload.get("type") != "access":
        raise UnauthorizedError("Invalid token type.", code="INVALID_TOKEN")
    return payload
