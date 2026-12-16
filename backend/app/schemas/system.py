"""Health, readiness, and platform foundation metadata schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel


class HealthResponse(BaseModel):
    """Liveness response schema."""

    status: Literal["ok"]
    service: str
    version: str
    environment: str
    timestamp: datetime


class ApplicationHealth(BaseModel):
    """Application runtime health details."""

    status: Literal["healthy"]
    service: str
    version: str
    environment: str


OperationalState = Literal["healthy", "degraded", "unavailable"]


class DependencyHealth(BaseModel):
    """Status of an individual infrastructure dependency."""

    status: Literal["healthy", "degraded", "unhealthy"]
    latency_ms: float | None = None
    detail: str | None = None
    metadata: dict[str, Any] | None = None


class ComponentHealth(BaseModel):
    """Operational diagnostic check using healthy / degraded / unavailable taxonomy."""

    status: OperationalState
    latency_ms: float | None = None
    detail: str | None = None
    remediation: str | None = None
    metadata: dict[str, Any] | None = None


class OperationalDiagnosticsResponse(BaseModel):
    """Non-sensitive comprehensive operational health snapshot across all subsystems."""

    status: OperationalState
    service: str
    version: str
    environment: str
    timestamp: datetime
    uptime_seconds: float
    components: dict[str, ComponentHealth]


class ApiHealthResponse(BaseModel):
    """Versioned /api/v1/health response reporting application and database separately."""

    status: Literal["ok", "degraded"]
    timestamp: datetime
    application: ApplicationHealth
    database: DependencyHealth
    storage: DependencyHealth
    diagnostics: OperationalDiagnosticsResponse | None = None


class ReadinessResponse(BaseModel):
    """Readiness response aggregating backing dependency checks."""

    status: Literal["ready", "degraded"]
    service: str
    version: str
    environment: str
    timestamp: datetime
    checks: dict[str, DependencyHealth]


class PhaseDescriptor(BaseModel):
    """Describes an implementation phase and its current status."""

    phase: int
    name: str
    status: Literal["completed", "in_progress", "planned"]


class SystemInfoResponse(BaseModel):
    """Non-sensitive platform foundation architecture metadata."""

    service: str
    version: str
    environment: str
    api_prefix: str
    storage_backend: str
    active_phase: int
    hierarchy: list[str]
    capabilities: list[str]
    roadmap: list[PhaseDescriptor]
