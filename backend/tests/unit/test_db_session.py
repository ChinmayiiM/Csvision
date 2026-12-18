"""Unit tests for SQLAlchemy engine lifecycle and transaction management."""

from __future__ import annotations

import pytest
from app.core.config import Settings
from app.db.session import (
    check_database_connection,
    create_db_engine,
    get_session_factory,
    session_scope,
)
from sqlalchemy import text


def test_session_scope_commits_and_rolls_back_transactions(test_settings: Settings) -> None:
    engine = create_db_engine(test_settings)
    factory = get_session_factory(engine)
    try:
        with session_scope(factory) as session:
            session.execute(text("CREATE TABLE _probe (id INTEGER PRIMARY KEY, val TEXT)"))
            session.execute(text("INSERT INTO _probe (id, val) VALUES (1, 'committed')"))
            assert check_database_connection(session) >= 0.0

        with pytest.raises(RuntimeError, match="trigger rollback"):
            with session_scope(factory) as session:
                session.execute(text("INSERT INTO _probe (id, val) VALUES (2, 'rolled_back')"))
                raise RuntimeError("trigger rollback")

        with session_scope(factory) as session:
            rows = session.execute(text("SELECT id, val FROM _probe ORDER BY id")).fetchall()
            assert rows == [(1, "committed")]
    finally:
        engine.dispose()
