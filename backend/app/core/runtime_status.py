"""Thread-safe in-process runtime status registry for background workers and shutdown."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass
class ReminderWorkerState:
    enabled: bool = False
    mode: str = "external_or_disabled"
    interval_seconds: int = 300
    thread_alive: bool = False
    running_cycle: bool = False
    started_at: datetime | None = None
    last_run_at: datetime | None = None
    last_success_at: datetime | None = None
    last_failure_at: datetime | None = None
    last_error_class: str | None = None
    consecutive_failures: int = 0
    cycles_completed: int = 0
    cycles_failed: int = 0
    cycles_skipped_overlap: int = 0
    last_summary: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "mode": self.mode,
            "interval_seconds": self.interval_seconds,
            "thread_alive": self.thread_alive,
            "running_cycle": self.running_cycle,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "last_run_at": self.last_run_at.isoformat() if self.last_run_at else None,
            "last_success_at": self.last_success_at.isoformat() if self.last_success_at else None,
            "last_failure_at": self.last_failure_at.isoformat() if self.last_failure_at else None,
            "last_error_class": self.last_error_class,
            "consecutive_failures": self.consecutive_failures,
            "cycles_completed": self.cycles_completed,
            "cycles_failed": self.cycles_failed,
            "cycles_skipped_overlap": self.cycles_skipped_overlap,
            "last_summary": dict(self.last_summary),
        }


@dataclass
class ExportWorkerState:
    active_jobs: int = 0
    completed_jobs: int = 0
    failed_jobs: int = 0
    skipped_duplicate_claims: int = 0
    recovered_stale_jobs: int = 0
    last_job_at: datetime | None = None
    last_job_id: str | None = None
    last_failure_at: datetime | None = None
    last_error_code: str | None = None
    last_error_class: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "active_jobs": self.active_jobs,
            "completed_jobs": self.completed_jobs,
            "failed_jobs": self.failed_jobs,
            "skipped_duplicate_claims": self.skipped_duplicate_claims,
            "recovered_stale_jobs": self.recovered_stale_jobs,
            "last_job_at": self.last_job_at.isoformat() if self.last_job_at else None,
            "last_job_id": self.last_job_id,
            "last_failure_at": self.last_failure_at.isoformat() if self.last_failure_at else None,
            "last_error_code": self.last_error_code,
            "last_error_class": self.last_error_class,
        }


class RuntimeStatusRegistry:
    """Thread-safe container of non-sensitive runtime telemetry for operational diagnostics."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.startup_at: datetime = _utc_now()
        self.shutting_down: bool = False
        self._reminder = ReminderWorkerState()
        self._exports = ExportWorkerState()

    def mark_shutting_down(self) -> None:
        with self._lock:
            self.shutting_down = True
            self._reminder.thread_alive = False
            self._reminder.running_cycle = False

    def uptime_seconds(self) -> float:
        return round(max(0.0, (_utc_now() - self.startup_at).total_seconds()), 2)

    # ---- Reminder worker telemetry ----

    def configure_reminder_worker(self, *, enabled: bool, interval_seconds: int) -> None:
        with self._lock:
            self._reminder.enabled = enabled
            self._reminder.mode = "in_process" if enabled else "external_or_disabled"
            self._reminder.interval_seconds = interval_seconds

    def record_reminder_thread_started(self) -> None:
        with self._lock:
            self._reminder.thread_alive = True
            self._reminder.started_at = _utc_now()

    def record_reminder_thread_stopped(self) -> None:
        with self._lock:
            self._reminder.thread_alive = False
            self._reminder.running_cycle = False

    def record_reminder_cycle_start(self) -> None:
        with self._lock:
            now = _utc_now()
            self._reminder.running_cycle = True
            self._reminder.last_run_at = now

    def record_reminder_cycle_success(self, summary: dict[str, Any]) -> None:
        safe_summary = {
            k: summary[k]
            for k in (
                "scanned",
                "upcoming_created",
                "overdue_created",
                "duplicates_skipped",
                "as_of",
            )
            if k in summary
        }
        with self._lock:
            now = _utc_now()
            self._reminder.running_cycle = False
            self._reminder.last_run_at = now
            self._reminder.last_success_at = now
            self._reminder.consecutive_failures = 0
            self._reminder.last_error_class = None
            self._reminder.cycles_completed += 1
            self._reminder.last_summary = safe_summary

    def record_reminder_cycle_failure(self, error_class: str) -> None:
        with self._lock:
            now = _utc_now()
            self._reminder.running_cycle = False
            self._reminder.last_run_at = now
            self._reminder.last_failure_at = now
            self._reminder.last_error_class = error_class[:80]
            self._reminder.consecutive_failures += 1
            self._reminder.cycles_failed += 1

    def record_reminder_cycle_skipped_overlap(self) -> None:
        with self._lock:
            self._reminder.cycles_skipped_overlap += 1

    def get_reminder_snapshot(self) -> dict[str, Any]:
        with self._lock:
            data = self._reminder.to_dict()
            data["shutting_down"] = self.shutting_down
            return data

    # ---- Export worker telemetry ----

    def record_export_started(self, job_id: str) -> None:
        with self._lock:
            self._exports.active_jobs += 1
            self._exports.last_job_at = _utc_now()
            self._exports.last_job_id = job_id

    def record_export_completed(self, job_id: str) -> None:
        with self._lock:
            self._exports.active_jobs = max(0, self._exports.active_jobs - 1)
            self._exports.completed_jobs += 1
            self._exports.last_job_at = _utc_now()
            self._exports.last_job_id = job_id

    def record_export_failed(self, job_id: str, *, error_code: str, error_class: str) -> None:
        with self._lock:
            self._exports.active_jobs = max(0, self._exports.active_jobs - 1)
            self._exports.failed_jobs += 1
            now = _utc_now()
            self._exports.last_job_at = now
            self._exports.last_failure_at = now
            self._exports.last_job_id = job_id
            self._exports.last_error_code = error_code[:64]
            self._exports.last_error_class = error_class[:80]

    def record_export_duplicate_claim_skipped(self) -> None:
        with self._lock:
            self._exports.skipped_duplicate_claims += 1

    def record_exports_recovered(self, count: int) -> None:
        if count <= 0:
            return
        with self._lock:
            self._exports.recovered_stale_jobs += count

    def get_export_snapshot(self) -> dict[str, Any]:
        with self._lock:
            data = self._exports.to_dict()
            data["shutting_down"] = self.shutting_down
            return data


_default_registry = RuntimeStatusRegistry()


def get_default_runtime_status() -> RuntimeStatusRegistry:
    """Return the process-wide fallback runtime telemetry registry."""
    return _default_registry
