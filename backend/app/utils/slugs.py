"""Slug generation and validation utilities for tenant workspaces and projects."""

from __future__ import annotations

import re

from app.core.exceptions import ValidationError

_SLUG_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_NON_ALNUM_PATTERN = re.compile(r"[^a-z0-9]+")


def validate_slug(raw_slug: str, *, field_name: str = "slug") -> str:
    """Validate and normalize a URL/storage-safe slug."""
    normalized = raw_slug.strip().lower()
    if len(normalized) < 2 or len(normalized) > 80:
        raise ValidationError(
            f"{field_name} must be between 2 and 80 characters.",
            details={"field": field_name},
        )
    if not _SLUG_PATTERN.match(normalized):
        raise ValidationError(
            f"{field_name} must contain only lowercase letters, numbers, and single hyphens.",
            details={"field": field_name},
        )
    return normalized


def slugify_name(name: str, *, field_name: str = "slug") -> str:
    """Derive a valid slug from a display name."""
    cleaned = _NON_ALNUM_PATTERN.sub("-", name.strip().lower()).strip("-")
    if len(cleaned) < 2:
        raise ValidationError(
            f"Unable to derive a valid {field_name} from the provided name; please specify one.",
            details={"field": field_name},
        )
    if len(cleaned) > 80:
        cleaned = cleaned[:80].rstrip("-")
    return validate_slug(cleaned, field_name=field_name)
