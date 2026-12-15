"""HTTP middleware for request ID propagation, body bounds, access logging, & security headers."""

from __future__ import annotations

import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable

from fastapi import Request, Response, status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.config import get_settings
from app.core.logging import request_id_ctx, scrub_sensitive_text
from app.schemas.common import ErrorDetail, ErrorResponse

logger = logging.getLogger("app.access")

_SAFE_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_MUTATION_METHODS = frozenset({"POST", "PUT", "PATCH"})


def _extract_or_generate_request_id(header_value: str | None) -> str:
    """Validate inbound X-Request-ID to prevent log injection, or issue a new UUID4."""
    if header_value and _SAFE_REQUEST_ID_PATTERN.match(header_value.strip()):
        return header_value.strip()
    return str(uuid.uuid4())


def _apply_security_headers(response: Response, *, request_id: str, path: str) -> None:
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    if path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers.setdefault("Pragma", "no-cache")


def _payload_too_large_response(*, max_bytes: int, request_id: str, path: str) -> JSONResponse:
    envelope = ErrorResponse(
        error=ErrorDetail(
            code="PAYLOAD_TOO_LARGE",
            message=f"Request body exceeds maximum allowed size of {max_bytes} bytes.",
            details={"max_bytes": max_bytes},
            request_id=request_id,
        )
    )
    res = JSONResponse(
        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
        content=envelope.model_dump(mode="json"),
    )
    _apply_security_headers(res, request_id=request_id, path=path)
    return res


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Attach correlation IDs, enforce body size bounds, emit logs & apply security headers."""

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = _extract_or_generate_request_id(request.headers.get("X-Request-ID"))
        token = request_id_ctx.set(request_id)
        request.state.request_id = request_id
        safe_path = scrub_sensitive_text(request.url.path)

        settings = getattr(request.app.state, "settings", None) or get_settings()
        start = time.perf_counter()
        status_code = 500
        exception_class: str | None = None
        try:
            if request.method in _MUTATION_METHODS:
                content_type = (request.headers.get("content-type") or "").lower()
                is_multipart = content_type.startswith("multipart/form-data")
                max_bytes = (
                    int(settings.CSV_MAX_FILE_SIZE_BYTES) + 1_048_576
                    if is_multipart
                    else int(settings.API_MAX_JSON_BODY_BYTES)
                )
                content_length_raw = request.headers.get("content-length")
                if content_length_raw:
                    try:
                        content_length = int(content_length_raw)
                    except ValueError:
                        content_length = -1
                    if content_length > max_bytes:
                        request.state.error_code = "PAYLOAD_TOO_LARGE"
                        res = _payload_too_large_response(
                            max_bytes=max_bytes, request_id=request_id, path=request.url.path
                        )
                        status_code = res.status_code
                        return res

                if not is_multipart:
                    chunks: list[bytes] = []
                    total_read = 0
                    async for chunk in request.stream():
                        total_read += len(chunk)
                        if total_read > max_bytes:
                            request.state.error_code = "PAYLOAD_TOO_LARGE"
                            res = _payload_too_large_response(
                                max_bytes=max_bytes, request_id=request_id, path=request.url.path
                            )
                            status_code = res.status_code
                            return res
                        chunks.append(chunk)
                    request._body = b"".join(chunks)

            response = await call_next(request)
            status_code = response.status_code
        except Exception as exc:
            exception_class = type(exc).__name__
            raise
        finally:
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            route_obj = request.scope.get("route")
            route_template = getattr(route_obj, "path", None) or safe_path
            path_params = request.scope.get("path_params") or {}
            extra: dict[str, object] = {
                "http_method": request.method,
                "path": safe_path,
                "route": route_template,
                "status_code": status_code,
                "duration_ms": duration_ms,
                "client_host": request.client.host if request.client else None,
            }
            for param_key, log_key in (
                ("workspace_id", "workspace_id"),
                ("project_id", "project_id"),
                ("task_id", "task_id"),
                ("export_id", "export_job_id"),
                ("dataset_id", "dataset_id"),
                ("dashboard_id", "dashboard_id"),
            ):
                val = path_params.get(param_key)
                if val:
                    extra[log_key] = str(val)
            err_code = getattr(request.state, "error_code", None)
            if err_code:
                extra["error_code"] = str(err_code)
            if exception_class:
                extra["exception_class"] = exception_class

            log_fn = logger.error if status_code >= 500 else logger.info
            log_fn(
                "HTTP %s %s -> %s (%.2fms)",
                request.method,
                safe_path,
                status_code,
                duration_ms,
                extra=extra,
            )
            request_id_ctx.reset(token)

        _apply_security_headers(response, request_id=request_id, path=request.url.path)
        return response
