"""Pytest fixtures for isolated backend unit and integration testing."""

from __future__ import annotations

import os
from collections.abc import Generator
from pathlib import Path

import pytest
from app.core.config import Settings, clear_settings_cache
from app.db.base import Base
from app.db.session import clear_db_engine_cache, create_db_engine, get_session_factory
from app.main import create_app
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session


def drop_all_tables(engine: Engine) -> None:
    """Drop all tables cleanly across dialects, breaking circular dataset active_version links."""
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("UPDATE datasets SET active_version_id = NULL")
    except SQLAlchemyError:
        pass
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def isolated_storage_dir(tmp_path: Path) -> Path:
    """Create an isolated temporary storage directory per test."""
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    return storage_dir


@pytest.fixture
def test_settings(tmp_path: Path, isolated_storage_dir: Path) -> Generator[Settings, None, None]:
    """Provide isolated test settings without reading production credentials."""
    clear_settings_cache()
    clear_db_engine_cache()

    db_url = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{(tmp_path / 'test.db').as_posix()}"
    settings = Settings(
        APP_NAME="Csvision – Multi-Project CSV & Workflow Platform",
        APP_ENV="test",
        APP_VERSION="0.1.0",
        DEBUG=False,
        LOG_LEVEL="WARNING",
        LOG_FORMAT="json",
        DATABASE_URL=db_url,
        STORAGE_BACKEND="local",
        LOCAL_STORAGE_PATH=isolated_storage_dir,
        STORAGE_CHUNK_SIZE_BYTES=4096,
        CSV_TEMP_DIR=tmp_path / "tmp_uploads",
        ALLOWED_ORIGINS=["http://localhost:5173", "http://localhost:3000"],
        AUTH_JWT_SECRET_KEY="test-only-jwt-signing-material-0123456789abcdef0123",
        DEV_IDENTITY_ENABLED=True,
        DEV_IDENTITY_EMAIL="dev.owner@test.analytics.local",
        DEV_IDENTITY_FULL_NAME="Test Development Owner",
    )
    yield settings
    clear_settings_cache()
    clear_db_engine_cache()


@pytest.fixture
def db_session(test_settings: Settings) -> Generator[Session, None, None]:
    """Provide an isolated SQLAlchemy session with schema created."""
    engine = create_db_engine(test_settings)
    Base.metadata.create_all(bind=engine)
    session_factory = get_session_factory(engine)
    session = session_factory()
    try:
        yield session
    finally:
        session.close()
        drop_all_tables(engine)
        engine.dispose()


@pytest.fixture
def client(test_settings: Settings) -> Generator[TestClient, None, None]:
    """Provide a FastAPI TestClient wired to isolated test settings and clean schema."""
    app = create_app(settings_override=test_settings)
    Base.metadata.create_all(bind=app.state.engine)
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        drop_all_tables(app.state.engine)
        app.state.engine.dispose()
