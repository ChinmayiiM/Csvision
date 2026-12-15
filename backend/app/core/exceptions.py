"""Centralized domain exceptions and FastAPI error handlers."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import InterfaceError, OperationalError, SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import request_id_ctx, scrub_sensitive_text
from app.schemas.common import ErrorDetail, ErrorResponse

logger = logging.getLogger(__name__)


class AppError(Exception):
    """Base application error translated into a standardized JSON error envelope."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "APPLICATION_ERROR",
        status_code: int = status.HTTP_400_BAD_REQUEST,
        details: dict[str, Any] | list[Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.details = details


class ConfigurationError(AppError):
    """Raised when required server configuration or backend selection is invalid."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            message,
            code="CONFIGURATION_ERROR",
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            details=details,
        )


class ValidationError(AppError):
    """Raised for domain-level input validation failures."""

    def __init__(self, message: str, *, details: dict[str, Any] | list[Any] | None = None) -> None:
        super().__init__(
            message,
            code="VALIDATION_ERROR",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            details=details,
        )


class NotFoundError(AppError):
    """Raised when a requested resource does not exist."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            message,
            code="NOT_FOUND",
            status_code=status.HTTP_404_NOT_FOUND,
            details=details,
        )


class UnauthorizedError(AppError):
    """Raised when an actor identity is missing, disabled, or unauthenticated."""

    def __init__(
        self,
        message: str = "Authentication is required.",
        *,
        code: str = "UNAUTHORIZED",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            code=code,
            status_code=status.HTTP_401_UNAUTHORIZED,
            details=details,
        )


class ForbiddenError(AppError):
    """Raised when an authenticated actor lacks permission for the requested action."""

    def __init__(
        self,
        message: str = "You do not have permission to perform this action.",
        *,
        code: str = "FORBIDDEN",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            code=code,
            status_code=status.HTTP_403_FORBIDDEN,
            details=details,
        )


class ConflictError(AppError):
    """Raised when an operation violates uniqueness or state invariants."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            message,
            code="CONFLICT",
            status_code=status.HTTP_409_CONFLICT,
            details=details,
        )


class PayloadTooLargeError(AppError):
    """Raised when an uploaded file exceeds configured size boundaries."""

    def __init__(
        self,
        message: str = "Uploaded file exceeds maximum allowed size.",
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            message,
            code="PAYLOAD_TOO_LARGE",
            status_code=413,
            details=details,
        )


class ServiceUnavailableError(AppError):
    """Raised when a required backing dependency is unavailable."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            message,
            code="SERVICE_UNAVAILABLE",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            details=details,
        )


class StorageError(AppError):
    """Base error for storage backend failures."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "STORAGE_ERROR",
        status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, code=code, status_code=status_code, details=details)


class StoragePathError(StorageError):
    """Raised when a storage key violates path containment or naming rules."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            message,
            code="INVALID_STORAGE_KEY",
            status_code=status.HTTP_400_BAD_REQUEST,
            details=details,
        )


class StorageObjectNotFoundError(StorageError):
    """Raised when a requested storage object does not exist."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            message,
            code="STORAGE_OBJECT_NOT_FOUND",
            status_code=status.HTTP_404_NOT_FOUND,
            details=details,
        )


class StorageObjectExistsError(StorageError):
    """Raised when attempting to overwrite an immutable storage object without overwrite=True."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            message,
            code="STORAGE_OBJECT_EXISTS",
            status_code=status.HTTP_409_CONFLICT,
            details=details,
        )


def _active_request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None) or request_id_ctx.get()


def _build_error_response(
    *,
    status_code: int,
    code: str,
    message: str,
    request_id: str | None,
    details: dict[str, Any] | list[Any] | None = None,
) -> JSONResponse:
    payload = ErrorResponse(
        error=ErrorDetail(
            code=code,
            message=message,
            details=details,
            request_id=request_id,
        )
    )
    return JSONResponse(status_code=status_code, content=payload.model_dump())


def _sanitize_validation_errors(errors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Strip non-JSON-serializable values from Pydantic validation error objects."""
    sanitized: list[dict[str, Any]] = []
    for err in errors:
        clean_err: dict[str, Any] = {
            "loc": list(err.get("loc", ())),
            "msg": str(err.get("msg", "Invalid input")),
            "type": str(err.get("type", "value_error")),
        }
        if "ctx" in err and isinstance(err["ctx"], dict):
            clean_err["ctx"] = {k: str(v) for k, v in err["ctx"].items()}
        sanitized.append(clean_err)
    return sanitized


def register_exception_handlers(app: FastAPI) -> None:
    """Register global exception handlers on the FastAPI application."""

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        req_id = _active_request_id(request)
        request.state.error_code = exc.code
        safe_path = scrub_sensitive_text(request.url.path)
        extra = {
            "error_code": exc.code,
            "exception_class": type(exc).__name__,
            "status_code": exc.status_code,
            "http_method": request.method,
            "path": safe_path,
        }
        if exc.status_code >= 500:
            logger.error("Application error: %s", exc.message, extra=extra)
        elif exc.status_code == status.HTTP_429_TOO_MANY_REQUESTS:
            logger.warning("Rate limit exceeded: %s", exc.message, extra=extra)
        return _build_error_response(
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            details=exc.details,
            request_id=req_id,
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        req_id = _active_request_id(request)
        code = "HTTP_ERROR"
        if exc.status_code == status.HTTP_404_NOT_FOUND:
            code = "NOT_FOUND"
        elif exc.status_code == status.HTTP_405_METHOD_NOT_ALLOWED:
            code = "METHOD_NOT_ALLOWED"
        request.state.error_code = code
        return _build_error_response(
            status_code=exc.status_code,
            code=code,
            message=str(exc.detail) if exc.detail else "HTTP request failed",
            request_id=req_id,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_exception(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        req_id = _active_request_id(request)
        request.state.error_code = "VALIDATION_ERROR"
        return _build_error_response(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="VALIDATION_ERROR",
            message="Request validation failed",
            details=_sanitize_validation_errors(list(exc.errors())),
            request_id=req_id,
        )

    @app.exception_handler(OperationalError)
    @app.exception_handler(InterfaceError)
    async def handle_database_unavailable(
        request: Request, exc: OperationalError | InterfaceError
    ) -> JSONResponse:
        req_id = _active_request_id(request)
        request.state.error_code = "DATABASE_UNAVAILABLE"
        logger.error(
            "Database connectivity failure during HTTP request",
            extra={
                "error_code": "DATABASE_UNAVAILABLE",
                "exception_class": type(exc).__name__,
                "status_code": status.HTTP_503_SERVICE_UNAVAILABLE,
                "http_method": request.method,
                "path": scrub_sensitive_text(request.url.path),
            },
        )
        return _build_error_response(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="DATABASE_UNAVAILABLE",
            message="Database service is temporarily unavailable.",
            request_id=req_id,
        )

    @app.exception_handler(SQLAlchemyError)
    async def handle_database_error(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        req_id = _active_request_id(request)
        request.state.error_code = "DATABASE_ERROR"
        logger.error(
            "Database error during HTTP request",
            extra={
                "error_code": "DATABASE_ERROR",
                "exception_class": type(exc).__name__,
                "status_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
                "http_method": request.method,
                "path": scrub_sensitive_text(request.url.path),
            },
        )
        return _build_error_response(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            code="DATABASE_ERROR",
            message="A database error occurred while processing the request.",
            request_id=req_id,
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_exception(request: Request, exc: Exception) -> JSONResponse:
        req_id = _active_request_id(request)
        request.state.error_code = "INTERNAL_SERVER_ERROR"
        logger.exception(
            "Unhandled server exception",
            exc_info=exc,
            extra={
                "error_code": "INTERNAL_SERVER_ERROR",
                "exception_class": type(exc).__name__,
                "status_code": status.HTTP_500_INTERNAL_SERVER_ERROR,
                "http_method": request.method,
                "path": scrub_sensitive_text(request.url.path),
            },
        )
        return _build_error_response(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            code="INTERNAL_SERVER_ERROR",
            message="An unexpected internal error occurred.",
            request_id=req_id,
        )
