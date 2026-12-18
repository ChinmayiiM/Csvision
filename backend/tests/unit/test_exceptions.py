"""Unit tests for centralized exception handling and standardized error envelopes."""

from __future__ import annotations

from app.core.config import Settings
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.main import create_app
from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import BaseModel


class _ProbePayload(BaseModel):
    count: int


def test_app_errors_validation_and_unhandled_exceptions_return_standard_envelope(
    test_settings: Settings,
) -> None:
    app = create_app(settings_override=test_settings)
    test_router = APIRouter()

    @test_router.get("/_test/not-found")
    def trigger_not_found() -> None:
        raise NotFoundError("Resource missing", details={"resource": "dataset"})

    @test_router.get("/_test/conflict")
    def trigger_conflict() -> None:
        raise ConflictError("Duplicate object")

    @test_router.get("/_test/domain-validation")
    def trigger_domain_validation() -> None:
        raise ValidationError("Invalid schema")

    @test_router.post("/_test/pydantic-validation")
    def trigger_pydantic(payload: _ProbePayload) -> dict[str, int]:
        return {"count": payload.count}

    @test_router.get("/_test/crash")
    def trigger_crash() -> None:
        raise RuntimeError("sensitive internal stack detail")

    app.include_router(test_router)

    with TestClient(app, raise_server_exceptions=False) as client:
        res_404 = client.get("/_test/not-found", headers={"X-Request-ID": "req-err-1"})
        assert res_404.status_code == 404
        assert res_404.json() == {
            "error": {
                "code": "NOT_FOUND",
                "message": "Resource missing",
                "details": {"resource": "dataset"},
                "request_id": "req-err-1",
            }
        }

        res_409 = client.get("/_test/conflict")
        assert res_409.status_code == 409
        assert res_409.json()["error"]["code"] == "CONFLICT"

        res_domain_422 = client.get("/_test/domain-validation")
        assert res_domain_422.status_code == 422
        assert res_domain_422.json()["error"]["code"] == "VALIDATION_ERROR"

        res_422 = client.post("/_test/pydantic-validation", json={"count": "not-an-int"})
        assert res_422.status_code == 422
        body_422 = res_422.json()
        assert body_422["error"]["code"] == "VALIDATION_ERROR"
        assert isinstance(body_422["error"]["details"], list)
        assert body_422["error"]["request_id"]

        res_500 = client.get("/_test/crash", headers={"X-Request-ID": "req-crash-1"})
        assert res_500.status_code == 500
        body_500 = res_500.json()
        assert body_500["error"]["code"] == "INTERNAL_SERVER_ERROR"
        assert "sensitive internal stack detail" not in body_500["error"]["message"]
        assert body_500["error"]["request_id"] == "req-crash-1"
