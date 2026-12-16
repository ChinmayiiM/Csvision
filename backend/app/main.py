"""FastAPI application factory and entry point."""

from __future__ import annotations

import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.health import router as health_router
from app.api.v1.router import api_v1_router
from app.core.config import Settings, get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.core.runtime_status import RuntimeStatusRegistry
from app.db.session import clear_db_engine_cache, create_db_engine, get_session_factory
from app.services.demo_seed_service import seed_demo_data_if_dev
from app.services.export_service import ExportService
from app.workers.task_reminders import run_loop

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage startup recovery, optional reminder worker, and graceful shutdown lifecycle."""
    settings: Settings = app.state.settings
    runtime_status: RuntimeStatusRegistry = app.state.runtime_status
    runtime_status.configure_reminder_worker(
        enabled=settings.TASK_REMINDER_ENABLED,
        interval_seconds=settings.TASK_REMINDER_INTERVAL_SECONDS,
    )
    logger.info(
        "Starting %s",
        settings.APP_NAME,
        extra={
            "env": settings.APP_ENV,
            "version": settings.APP_VERSION,
            "task_reminder_enabled": settings.TASK_REMINDER_ENABLED,
        },
    )

    # Best-effort recovery of stale export jobs left behind by crashes or restarts.
    try:
        with app.state.session_factory() as db:
            ExportService.recover_stale_jobs(db, settings, runtime_status=runtime_status)
    except Exception as exc:
        logger.warning(
            "Startup export job recovery skipped",
            extra={"exception_class": type(exc).__name__},
        )

    # Idempotent development-only seed for demo workspace, project, and role accounts.
    if settings.APP_ENV == "development":
        try:
            with app.state.session_factory() as db:
                seed_demo_data_if_dev(db, settings)
        except Exception as exc:
            logger.warning(
                "Development demo seed skipped",
                extra={"exception_class": type(exc).__name__},
            )

    stop_event: threading.Event | None = None
    reminder_thread: threading.Thread | None = None
    if settings.TASK_REMINDER_ENABLED:
        stop_event = threading.Event()
        reminder_thread = threading.Thread(
            target=run_loop,
            args=(stop_event,),
            kwargs={
                "session_factory": app.state.session_factory,
                "settings": settings,
                "runtime_status": runtime_status,
            },
            name="task-reminder-worker",
            daemon=True,
        )
        reminder_thread.start()
        logger.info(
            "In-process task reminder worker started",
            extra={"interval_seconds": settings.TASK_REMINDER_INTERVAL_SECONDS},
        )
    try:
        yield
    finally:
        runtime_status.mark_shutting_down()
        if stop_event is not None:
            stop_event.set()
        if reminder_thread is not None:
            reminder_thread.join(timeout=5.0)
            if reminder_thread.is_alive():
                logger.warning(
                    "In-process task reminder worker did not terminate within shutdown timeout."
                )
        engine = getattr(app.state, "engine", None)
        if engine is not None:
            engine.dispose()
        clear_db_engine_cache()
        logger.info("Shutting down %s", settings.APP_NAME)


def create_app(settings_override: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    settings = settings_override or get_settings()
    configure_logging(level=settings.LOG_LEVEL, log_format=settings.LOG_FORMAT)

    engine = create_db_engine(settings)
    session_factory = get_session_factory(engine)
    runtime_status = RuntimeStatusRegistry()
    runtime_status.configure_reminder_worker(
        enabled=settings.TASK_REMINDER_ENABLED,
        interval_seconds=settings.TASK_REMINDER_INTERVAL_SECONDS,
    )

    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        debug=settings.DEBUG,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url=f"{settings.API_V1_PREFIX}/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.runtime_status = runtime_status

    allow_credentials = "*" not in settings.ALLOWED_ORIGINS
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.ALLOWED_ORIGINS,
        allow_credentials=allow_credentials,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
    )
    app.add_middleware(RequestContextMiddleware)

    register_exception_handlers(app)

    app.include_router(health_router)
    app.include_router(api_v1_router, prefix=settings.API_V1_PREFIX)

    return app


app = create_app()
