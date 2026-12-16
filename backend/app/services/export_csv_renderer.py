"""Streaming, formula-safe RFC-4180 CSV renderers for exports."""

from __future__ import annotations

import contextlib
import csv
import time
from pathlib import Path
from typing import Any

import duckdb

from app.core.exceptions import AppError
from app.services.export_safety import compute_file_sha256_and_size, format_csv_cell


def render_duckdb_query_to_csv_file(
    conn: duckdb.DuckDBPyConnection,
    sql: str,
    params: list[Any],
    *,
    columns: list[str],
    output_path: Path,
    max_rows: int,
    max_bytes: int,
    timeout_seconds: float,
    chunk_size: int = 1000,
) -> tuple[int, int, str]:
    """Stream DuckDB query rows in bounded chunks into a formula-safe UTF-8 CSV file."""
    import threading

    def _safe_interrupt() -> None:
        with contextlib.suppress(Exception):
            conn.interrupt()

    timer = threading.Timer(timeout_seconds, _safe_interrupt)
    timer.daemon = True
    timer.start()
    row_count = 0
    try:
        cursor = conn.execute(sql, params)
        with output_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, quoting=csv.QUOTE_MINIMAL)
            writer.writerow([format_csv_cell(col) for col in columns])
            next_byte_check = 0
            while True:
                batch = cursor.fetchmany(chunk_size)
                if not batch:
                    break
                for row in batch:
                    row_count += 1
                    if row_count > max_rows:
                        raise AppError(
                            f"Export exceeds maximum row limit of {max_rows}.",
                            code="EXPORT_LIMIT_EXCEEDED",
                            status_code=422,
                        )
                    writer.writerow([format_csv_cell(v) for v in row])
                if row_count >= next_byte_check:
                    handle.flush()
                    if output_path.stat().st_size > max_bytes:
                        raise AppError(
                            f"Export artifact exceeds maximum size of {max_bytes} bytes.",
                            code="EXPORT_LIMIT_EXCEEDED",
                            status_code=422,
                        )
                    next_byte_check = row_count + chunk_size
            handle.flush()
    except duckdb.InterruptException as exc:
        raise AppError(
            "Export query timed out before completion.",
            code="EXPORT_LIMIT_EXCEEDED",
            status_code=504,
        ) from exc
    finally:
        timer.cancel()

    checksum, byte_size = compute_file_sha256_and_size(output_path)
    if byte_size > max_bytes:
        raise AppError(
            f"Export artifact exceeds maximum size of {max_bytes} bytes.",
            code="EXPORT_LIMIT_EXCEEDED",
            status_code=422,
        )
    return row_count, byte_size, checksum


def render_structured_sections_to_csv_file(
    output_path: Path,
    *,
    title: str,
    sections: list[dict[str, Any]],
    max_bytes: int,
) -> tuple[int, int, str]:
    """Render structured analytical or dashboard report sections into bounded CSV."""
    total_rows = 0
    with output_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, quoting=csv.QUOTE_MINIMAL)
        writer.writerow(["Report Title", format_csv_cell(title)])
        writer.writerow(
            ["Generated Timestamp (UTC)", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())]
        )

        for sec in sections:
            headers = sec.get("headers") or []
            rows = sec.get("rows") or []
            kv_pairs = sec.get("key_values") or []
            if not rows and not kv_pairs:
                continue
            writer.writerow([])
            writer.writerow([f"## {format_csv_cell(sec.get('title', 'Section'))}"])
            if kv_pairs:
                for k, v in kv_pairs:
                    writer.writerow([format_csv_cell(k), format_csv_cell(v)])
                    total_rows += 1
            if headers:
                writer.writerow([format_csv_cell(h) for h in headers])
                for r in rows:
                    writer.writerow([format_csv_cell(v) for v in r])
                    total_rows += 1

        handle.flush()

    checksum, byte_size = compute_file_sha256_and_size(output_path)
    if byte_size > max_bytes:
        raise AppError(
            f"Export artifact exceeds maximum size of {max_bytes} bytes.",
            code="EXPORT_LIMIT_EXCEEDED",
            status_code=422,
        )
    return total_rows, byte_size, checksum
