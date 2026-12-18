"""Integration tests for request correlation, security headers, CORS, and error formatting."""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient


def test_request_id_echo_and_sanitization(client: TestClient) -> None:
    valid_res = client.get("/health", headers={"X-Request-ID": "trace-abc-123"})
    assert valid_res.status_code == 200
    assert valid_res.headers["X-Request-ID"] == "trace-abc-123"

    # Rejects unsafe characters / log-injection attempts and issues a fresh UUID4.
    invalid_res = client.get("/health", headers={"X-Request-ID": "bad value with spaces!"})
    assert invalid_res.status_code == 200
    generated_id = invalid_res.headers["X-Request-ID"]
    assert generated_id != "bad value with spaces!"
    parsed = uuid.UUID(generated_id)
    assert parsed.version == 4


def test_security_headers_present_on_responses(client: TestClient) -> None:
    response = client.get("/health")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert "geolocation=()" in response.headers["Permissions-Policy"]


def test_unknown_route_returns_standard_404_error(client: TestClient) -> None:
    response = client.get("/api/v1/nonexistent-endpoint", headers={"X-Request-ID": "req-404"})
    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "NOT_FOUND",
            "message": "Not Found",
            "details": None,
            "request_id": "req-404",
        }
    }


def test_cors_allows_configured_origin_and_blocks_unknown_origin(client: TestClient) -> None:
    allowed = client.options(
        "/api/v1/system/info",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert allowed.status_code == 200
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:5173"

    disallowed = client.options(
        "/api/v1/system/info",
        headers={
            "Origin": "https://untrusted.example.com",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert "access-control-allow-origin" not in disallowed.headers
