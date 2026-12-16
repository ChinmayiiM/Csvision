"""Common API schemas shared across endpoints."""

from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class ErrorDetail(BaseModel):
    """Standardized error payload body."""

    code: str
    message: str
    details: dict[str, Any] | list[Any] | None = None
    request_id: str | None = None


class ErrorResponse(BaseModel):
    """Top-level error response envelope."""

    error: ErrorDetail


class PaginationMeta(BaseModel):
    """Standard pagination metadata contract for list endpoints."""

    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)


class PaginatedResponse(BaseModel, Generic[T]):
    """Generic paginated list response envelope."""

    items: list[T]
    meta: PaginationMeta
