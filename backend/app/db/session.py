"""Database engine, session factory, and connectivity probes."""

from __future__ import annotations

import time
from collections.abc import Generator
from contextlib import contextmanager
from functools import lru_cache
from typing import Any

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings


def create_db_engine(settings: Settings) -> Engine:
    """Create a SQLAlchemy engine configured for PostgreSQL or SQLite test runs."""
    url = settings.DATABASE_URL
    engine_kwargs: dict[str, Any] = {
        "echo": settings.DB_ECHO,
        "future": True,
    }

    if url.startswith("sqlite"):
        engine_kwargs["connect_args"] = {"check_same_thread": False}
    else:
        engine_kwargs["pool_pre_ping"] = True
        engine_kwargs["pool_size"] = settings.DB_POOL_SIZE
        engine_kwargs["max_overflow"] = settings.DB_MAX_OVERFLOW

    engine = create_engine(url, **engine_kwargs)

    if url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _enable_sqlite_foreign_keys(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


@lru_cache
def get_engine() -> Engine:
    """Return a cached SQLAlchemy Engine bound to current application settings."""
    return create_db_engine(get_settings())


def get_session_factory(engine: Engine | None = None) -> sessionmaker[Session]:
    """Build a sessionmaker for the supplied or default application engine."""
    target_engine = engine or get_engine()
    return sessionmaker(
        bind=target_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )


def clear_db_engine_cache() -> None:
    """Dispose and clear the cached engine (primarily for test isolation)."""
    if get_engine.cache_info().currsize > 0:
        get_engine().dispose()
    get_engine.cache_clear()


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a scoped database session."""
    session_local = get_session_factory()
    db = session_local()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope(
    session_factory: sessionmaker[Session] | None = None,
) -> Generator[Session, None, None]:
    """Context manager providing a transactional database session scope."""
    factory = session_factory or get_session_factory()
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def check_database_connection(db: Session) -> float:
    """Execute a lightweight SQL probe and return elapsed latency in milliseconds."""
    start = time.perf_counter()
    db.execute(text("SELECT 1"))
    return round((time.perf_counter() - start) * 1000, 2)
