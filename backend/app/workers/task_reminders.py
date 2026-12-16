"""Standalone CLI & lightweight background worker for UTC task deadline reminders."""

from __future__ import annotations

import argparse
import logging
import signal
import threading
import time
from typing import Any

from sqlalchemy.exc import OperationalError

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.core.runtime_status import RuntimeStatusRegistry, get_default_runtime_status
from app.db.session import create_db_engine, get_session_factory
from app.services.task_reminder_service import TaskReminderService

logger = logging.getLogger("app.workers.task_reminders")

_cycle_lock = threading.Lock()


def _execute_cycle_safely(
    session_factory,
    *,
    settings: Settings,
    runtime_status: RuntimeStatusRegistry,
    upcoming_windows_hours: list[int] | None = None,
    overdue_enabled: bool | None = None,
    stop_event: threading.Event | None = None,
    max_transient_retries: int = 1,
) -> dict[str, Any] | None:
    """Run one non-overlapping reminder cycle with rollback cleanup & transient retry."""
    if not _cycle_lock.acquire(blocking=False):
        runtime_status.record_reminder_cycle_skipped_overlap()
        logger.warning(
            "Skipped overlapping task reminder cycle",
            extra={"worker": "task_reminders", "outcome": "skipped_overlap"},
        )
        return None

    start_perf = time.perf_counter()
    runtime_status.record_reminder_cycle_start()
    try:
        attempt = 0
        while True:
            db = session_factory()
            try:
                summary = TaskReminderService.run_reminder_cycle(
                    db,
                    upcoming_windows_hours=upcoming_windows_hours,
                    overdue_enabled=overdue_enabled,
                    batch_size=settings.TASK_REMINDER_BATCH_SIZE,
                )
                duration_ms = round((time.perf_counter() - start_perf) * 1000, 2)
                runtime_status.record_reminder_cycle_success(summary)
                logger.info(
                    "Task reminder cycle completed",
                    extra={
                        "worker": "task_reminders",
                        "outcome": "completed",
                        "duration_ms": duration_ms,
                        "attempt": attempt + 1,
                        **summary,
                    },
                )
                return summary
            except OperationalError as exc:
                if db.in_transaction():
                    db.rollback()
                if attempt < max_transient_retries and (
                    stop_event is None or not stop_event.is_set()
                ):
                    attempt += 1
                    logger.warning(
                        "Transient database error during task reminder cycle; retrying once",
                        extra={
                            "worker": "task_reminders",
                            "exception_class": type(exc).__name__,
                            "attempt": attempt,
                        },
                    )
                    if stop_event is not None:
                        if stop_event.wait(timeout=0.5):
                            return None
                    continue
                runtime_status.record_reminder_cycle_failure(type(exc).__name__)
                logger.error(
                    "Task reminder cycle failed after retry",
                    extra={
                        "worker": "task_reminders",
                        "outcome": "failed",
                        "exception_class": type(exc).__name__,
                        "duration_ms": round((time.perf_counter() - start_perf) * 1000, 2),
                    },
                )
                raise
            except Exception as exc:
                if db.in_transaction():
                    db.rollback()
                runtime_status.record_reminder_cycle_failure(type(exc).__name__)
                logger.error(
                    "Task reminder cycle failed",
                    extra={
                        "worker": "task_reminders",
                        "outcome": "failed",
                        "exception_class": type(exc).__name__,
                        "duration_ms": round((time.perf_counter() - start_perf) * 1000, 2),
                    },
                )
                raise
            finally:
                if db.in_transaction():
                    db.rollback()
                db.close()
    finally:
        _cycle_lock.release()


def run_once(
    *,
    settings: Settings | None = None,
    upcoming_windows_hours: list[int] | None = None,
    overdue_enabled: bool | None = None,
    runtime_status: RuntimeStatusRegistry | None = None,
) -> dict[str, Any]:
    """Execute a single idempotent task reminder pass and return summary metrics."""
    resolved = settings or get_settings()
    rt = runtime_status or get_default_runtime_status()
    engine = create_db_engine(resolved)
    session_factory = get_session_factory(engine)
    try:
        summary = _execute_cycle_safely(
            session_factory,
            settings=resolved,
            runtime_status=rt,
            upcoming_windows_hours=upcoming_windows_hours,
            overdue_enabled=overdue_enabled,
        )
        return summary or {
            "scanned": 0,
            "upcoming_created": 0,
            "overdue_created": 0,
            "duplicates_skipped": 0,
            "skipped_overlap": True,
        }
    finally:
        engine.dispose()


def run_loop(
    stop_event: threading.Event,
    *,
    session_factory,
    settings: Settings,
    upcoming_windows_hours: list[int] | None = None,
    overdue_enabled: bool | None = None,
    interval_seconds: int | None = None,
    runtime_status: RuntimeStatusRegistry | None = None,
) -> None:
    """Continuously run reminder passes with heartbeat telemetry until `stop_event` is set."""
    rt = runtime_status or get_default_runtime_status()
    interval = interval_seconds or settings.TASK_REMINDER_INTERVAL_SECONDS
    rt.record_reminder_thread_started()
    try:
        while not stop_event.is_set():
            try:
                _execute_cycle_safely(
                    session_factory,
                    settings=settings,
                    runtime_status=rt,
                    upcoming_windows_hours=upcoming_windows_hours,
                    overdue_enabled=overdue_enabled,
                    stop_event=stop_event,
                )
            except Exception as exc:
                logger.debug(
                    "Task reminder loop continuing after failed cycle",
                    extra={"worker": "task_reminders", "exception_class": type(exc).__name__},
                )
            stop_event.wait(timeout=interval)
    finally:
        rt.record_reminder_thread_stopped()


def _parse_windows_arg(raw: str | None) -> list[int] | None:
    if not raw:
        return None
    windows: list[int] = []
    for part in raw.split(","):
        cleaned = part.strip()
        if cleaned:
            val = int(cleaned)
            if val < 1 or val > 720:
                raise argparse.ArgumentTypeError("Window hours must be between 1 and 720.")
            windows.append(val)
    return sorted(set(windows)) or None


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint (`python -m app.workers.task_reminders`)."""
    parser = argparse.ArgumentParser(description="Run UTC task deadline & overdue reminder worker.")
    parser.add_argument(
        "--once",
        action="store_true",
        help="Execute one reminder cycle cleanly and exit (ideal for cron/CronJob).",
    )
    parser.add_argument(
        "--interval-seconds",
        type=int,
        default=None,
        help="Polling interval in seconds when running continuously.",
    )
    parser.add_argument(
        "--upcoming-hours",
        type=str,
        default=None,
        help="Comma-separated reminder hours before deadline (e.g. '24,2').",
    )
    parser.add_argument(
        "--no-overdue",
        action="store_true",
        help="Disable overdue reminders for this run.",
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    configure_logging(level=settings.LOG_LEVEL, log_format=settings.LOG_FORMAT)
    windows = _parse_windows_arg(args.upcoming_hours)
    overdue_flag = False if args.no_overdue else None

    if args.once:
        run_once(
            settings=settings,
            upcoming_windows_hours=windows,
            overdue_enabled=overdue_flag,
        )
        return 0

    stop_event = threading.Event()

    def _handle_stop(_signum, _frame) -> None:
        stop_event.set()

    signal.signal(signal.SIGINT, _handle_stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_stop)

    engine = create_db_engine(settings)
    session_factory = get_session_factory(engine)
    logger.info(
        "Starting continuous task reminder worker",
        extra={
            "worker": "task_reminders",
            "interval_seconds": args.interval_seconds or settings.TASK_REMINDER_INTERVAL_SECONDS,
            "upcoming_windows_hours": windows or settings.TASK_REMINDER_UPCOMING_WINDOWS_HOURS,
            "overdue_enabled": (
                settings.TASK_REMINDER_OVERDUE_ENABLED if overdue_flag is None else overdue_flag
            ),
        },
    )
    try:
        run_loop(
            stop_event,
            session_factory=session_factory,
            settings=settings,
            upcoming_windows_hours=windows,
            overdue_enabled=overdue_flag,
            interval_seconds=args.interval_seconds,
        )
    finally:
        engine.dispose()
        logger.info("Task reminder worker stopped.", extra={"worker": "task_reminders"})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
