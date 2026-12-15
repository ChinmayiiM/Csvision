"""Safe DuckDB execution, identifier quoting, and streaming Parquet materialization."""

from __future__ import annotations

import math
import tempfile
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
from fastapi import status

from app.core.exceptions import AppError, StorageObjectNotFoundError, ValidationError
from app.storage.base import StorageBackend


def quote_ident(identifier: str) -> str:
    """Safely double-quote a DuckDB SQL identifier after escaping embedded quotes."""
    return '"' + identifier.replace('"', '""') + '"'


def quote_literal(value: str) -> str:
    """Safely single-quote a SQL string literal."""
    return "'" + value.replace("'", "''") + "'"


def validate_columns_exist(
    requested_columns: list[str],
    available_columns: list[str] | set[str],
) -> None:
    """Reject any client-supplied column reference not present in the dataset schema."""
    available_set = set(available_columns)
    missing = [col for col in requested_columns if col not in available_set]
    if missing:
        raise ValidationError(
            f"Unknown column(s): {', '.join(missing)}",
            details={"code": "INVALID_COLUMN_REFERENCE", "columns": missing},
        )


def to_json_scalar(value: Any) -> Any:
    """Normalize DuckDB/Decimal/datetime values into JSON-safe Python primitives."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, Decimal):
        f_val = float(value)
        return None if (math.isnan(f_val) or math.isinf(f_val)) else f_val
    if isinstance(value, float):
        return None if (math.isnan(value) or math.isinf(value)) else value
    if isinstance(value, datetime | date):
        return value.isoformat()
    return str(value)


def truncate_example(value: Any, max_len: int = 80) -> str:
    """Convert an example cell value to a bounded, safe display string."""
    text = "" if value is None else str(value)
    if len(text) > max_len:
        return f"{text[: max_len - 3]}..."
    return text


@contextmanager
def materialized_storage_file(
    storage: StorageBackend,
    storage_key: str,
    temp_dir: Path,
    *,
    suffix: str = ".parquet",
) -> Iterator[Path]:
    """Stream an object from StorageBackend into an isolated temporary file and clean up."""
    if not storage.exists(storage_key):
        raise StorageObjectNotFoundError(
            "Analytical dataset artifact is missing from storage.",
            details={"code": "ANALYTICAL_ARTIFACT_MISSING"},
        )
    temp_dir.mkdir(parents=True, exist_ok=True)
    local_path = temp_dir / f"mat_{uuid.uuid4().hex}{suffix}"
    try:
        with local_path.open("wb") as handle:
            for chunk in storage.open_stream(storage_key):
                handle.write(chunk)
        yield local_path
    finally:
        local_path.unlink(missing_ok=True)


@contextmanager
def duckdb_connection(
    temp_dir: Path,
    *,
    memory_limit: str = "256MB",
    threads: int = 2,
) -> Iterator[duckdb.DuckDBPyConnection]:
    """Open an isolated bounded-memory DuckDB connection and clean up spill files."""
    import shutil

    temp_dir.mkdir(parents=True, exist_ok=True)
    spill_dir = Path(tempfile.mkdtemp(dir=temp_dir, prefix="duckdb_work_"))
    conn = duckdb.connect(":memory:")
    try:
        conn.execute(f"SET memory_limit={quote_literal(memory_limit)}")
        conn.execute(f"SET threads={int(threads)}")
        conn.execute("SET temp_directory=?", [str(spill_dir)])
        yield conn
    finally:
        conn.close()
        shutil.rmtree(spill_dir, ignore_errors=True)


def execute_duckdb_fetchall(
    conn: duckdb.DuckDBPyConnection,
    sql: str,
    params: list[Any] | None = None,
    *,
    timeout_seconds: float = 15.0,
) -> list[tuple[Any, ...]]:
    """Execute a DuckDB SQL statement with a wall-clock interrupt guard."""

    def _safe_interrupt() -> None:
        with suppress(Exception):
            conn.interrupt()

    timer = threading.Timer(timeout_seconds, _safe_interrupt)
    timer.daemon = True
    timer.start()
    try:
        cursor = conn.execute(sql, params or [])
        return cursor.fetchall()
    except duckdb.InterruptException as exc:
        raise AppError(
            "Analytical query exceeded the configured execution time limit.",
            code="ANALYTICAL_QUERY_TIMEOUT",
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            details={"timeout_seconds": timeout_seconds},
        ) from exc
    finally:
        timer.cancel()
