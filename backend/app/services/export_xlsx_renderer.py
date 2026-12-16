"""Formatted, bounded, formula-safe XLSX workbook renderers via openpyxl."""

from __future__ import annotations

import contextlib
import threading
from pathlib import Path
from typing import Any

import duckdb
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.core.exceptions import AppError
from app.services.export_safety import (
    compute_file_sha256_and_size,
    normalize_xlsx_cell_value,
    unique_sheet_name,
)

_HEADER_FILL = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
_HEADER_FONT = Font(bold=True, color="FFFFFF", size=11)
_META_KEY_FONT = Font(bold=True, color="0F172A", size=10)


def render_duckdb_query_to_xlsx_file(
    conn: duckdb.DuckDBPyConnection,
    sql: str,
    params: list[Any],
    *,
    columns: list[str],
    metadata_rows: list[tuple[str, Any]],
    output_path: Path,
    max_rows: int,
    max_bytes: int,
    timeout_seconds: float,
    chunk_size: int = 1000,
) -> tuple[int, int, str]:
    """Stream DuckDB query rows into a multi-sheet openpyxl write-only workbook cleanly."""
    wb = Workbook(write_only=True)
    seen_names: set[str] = set()
    data_ws = wb.create_sheet(title=unique_sheet_name("Dataset Rows", seen_names))
    data_ws.freeze_panes = "A2"
    for idx, col in enumerate(columns, start=1):
        data_ws.column_dimensions[get_column_letter(idx)].width = min(max(len(col) + 5, 14), 48)

    header_cells = []
    for col in columns:
        cell = WriteOnlyCell(data_ws, value=normalize_xlsx_cell_value(col)[0])
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = Alignment(horizontal="left", vertical="center")
        header_cells.append(cell)
    data_ws.append(header_cells)

    def _safe_interrupt() -> None:
        with contextlib.suppress(Exception):
            conn.interrupt()

    timer = threading.Timer(timeout_seconds, _safe_interrupt)
    timer.daemon = True
    timer.start()
    row_count = 0
    try:
        try:
            cursor = conn.execute(sql, params)
            while True:
                batch = cursor.fetchmany(chunk_size)
                if not batch:
                    break
                for row in batch:
                    row_count += 1
                    if row_count > max_rows:
                        raise AppError(
                            f"XLSX export exceeds maximum row limit of {max_rows}.",
                            code="EXPORT_LIMIT_EXCEEDED",
                            status_code=422,
                        )
                    data_ws.append([normalize_xlsx_cell_value(val)[0] for val in row])
        except duckdb.InterruptException as exc:
            raise AppError(
                "Export query timed out before completion.",
                code="EXPORT_LIMIT_EXCEEDED",
                status_code=504,
            ) from exc
        finally:
            timer.cancel()

        meta_ws = wb.create_sheet(title=unique_sheet_name("Report Metadata", seen_names))
        meta_ws.freeze_panes = "A2"
        meta_ws.column_dimensions["A"].width = 30
        meta_ws.column_dimensions["B"].width = 60
        mh1 = WriteOnlyCell(meta_ws, value="Field")
        mh1.font = _HEADER_FONT
        mh1.fill = _HEADER_FILL
        mh2 = WriteOnlyCell(meta_ws, value="Value")
        mh2.font = _HEADER_FONT
        mh2.fill = _HEADER_FILL
        meta_ws.append([mh1, mh2])
        for k, v in metadata_rows:
            kc = WriteOnlyCell(meta_ws, value=normalize_xlsx_cell_value(k)[0])
            kc.font = _META_KEY_FONT
            clean_v, num_fmt, force_str = normalize_xlsx_cell_value(v)
            vc = WriteOnlyCell(meta_ws, value=clean_v)
            if force_str:
                vc.data_type = "s"
            if num_fmt:
                vc.number_format = num_fmt
            meta_ws.append([kc, vc])

        wb.save(output_path)
    except Exception:
        wb.close()
        raise
    checksum, byte_size = compute_file_sha256_and_size(output_path)
    if byte_size > max_bytes:
        raise AppError(
            f"Export artifact exceeds maximum size of {max_bytes} bytes.",
            code="EXPORT_LIMIT_EXCEEDED",
            status_code=422,
        )
    return row_count, byte_size, checksum


def render_workbook_sections_to_xlsx_file(
    output_path: Path,
    *,
    sheets: list[dict[str, Any]],
    max_sheets: int,
    max_rows_per_sheet: int,
    max_bytes: int,
) -> tuple[int, int, str]:
    """Create a rich styled multi-sheet Excel workbook skipping empty sections cleanly."""
    non_empty_sheets = [s for s in sheets if (s.get("rows") or s.get("key_values"))]
    if len(non_empty_sheets) > max_sheets:
        raise AppError(
            f"Workbook sheet count ({len(non_empty_sheets)}) exceeds maximum of {max_sheets}.",
            code="EXPORT_LIMIT_EXCEEDED",
            status_code=422,
        )

    wb = Workbook()
    default_ws = wb.active
    seen_names: set[str] = set()
    total_rows = 0

    for sheet_idx, spec in enumerate(non_empty_sheets):
        sheet_title = unique_sheet_name(
            str(spec.get("title") or f"Sheet {sheet_idx + 1}"), seen_names
        )
        ws = default_ws if sheet_idx == 0 else wb.create_sheet(title=sheet_title)
        if sheet_idx == 0:
            ws.title = sheet_title

        col_widths: dict[int, int] = {}
        current_row = 1
        kv_pairs: list[tuple[str, Any]] = list(spec.get("key_values") or [])
        headers: list[str] = list(spec.get("headers") or [])
        rows: list[list[Any]] = list(spec.get("rows") or [])

        if kv_pairs:
            for h_idx, h_text in enumerate(("Attribute", "Value"), start=1):
                c = ws.cell(row=current_row, column=h_idx, value=h_text)
                c.font = _HEADER_FONT
                c.fill = _HEADER_FILL
                c.alignment = Alignment(horizontal="left", vertical="center")
                col_widths[h_idx] = max(col_widths.get(h_idx, 12), len(h_text) + 4)
            ws.freeze_panes = "A2"
            current_row += 1
            for k, v in kv_pairs:
                k_clean, _, _ = normalize_xlsx_cell_value(k)
                kc = ws.cell(row=current_row, column=1, value=k_clean)
                kc.font = _META_KEY_FONT
                v_clean, v_fmt, v_str = normalize_xlsx_cell_value(v)
                vc = ws.cell(row=current_row, column=2, value=v_clean)
                if v_str:
                    vc.data_type = "s"
                if v_fmt:
                    vc.number_format = v_fmt
                col_widths[1] = min(max(col_widths.get(1, 14), len(str(k_clean or "")) + 4), 40)
                col_widths[2] = min(max(col_widths.get(2, 16), len(str(v_clean or "")) + 4), 60)
                current_row += 1
                total_rows += 1
            if headers:
                current_row += 1

        if headers:
            if len(rows) > max_rows_per_sheet:
                raise AppError(
                    f"Sheet '{sheet_title}' row count ({len(rows)}) exceeds maximum of "
                    f"{max_rows_per_sheet}.",
                    code="EXPORT_LIMIT_EXCEEDED",
                    status_code=422,
                )
            header_row_idx = current_row
            for h_idx, h_text in enumerate(headers, start=1):
                clean_h, _, _ = normalize_xlsx_cell_value(h_text)
                c = ws.cell(row=header_row_idx, column=h_idx, value=clean_h)
                c.font = _HEADER_FONT
                c.fill = _HEADER_FILL
                c.alignment = Alignment(horizontal="left", vertical="center")
                col_widths[h_idx] = min(
                    max(col_widths.get(h_idx, 12), len(str(clean_h or "")) + 4), 50
                )
            if not kv_pairs:
                ws.freeze_panes = f"A{header_row_idx + 1}"
            current_row += 1

            for r in rows:
                for c_idx, val in enumerate(r, start=1):
                    clean_v, num_fmt, force_str = normalize_xlsx_cell_value(val)
                    cell = ws.cell(row=current_row, column=c_idx, value=clean_v)
                    if force_str:
                        cell.data_type = "s"
                    if num_fmt:
                        cell.number_format = num_fmt
                    col_widths[c_idx] = min(
                        max(col_widths.get(c_idx, 12), len(str(clean_v or "")) + 3), 55
                    )
                current_row += 1
                total_rows += 1

            if rows:
                last_col = get_column_letter(len(headers))
                ws.auto_filter.ref = f"A{header_row_idx}:{last_col}{current_row - 1}"

        for col_idx, width in col_widths.items():
            ws.column_dimensions[get_column_letter(col_idx)].width = max(width, 12)

    wb.save(output_path)
    checksum, byte_size = compute_file_sha256_and_size(output_path)
    if byte_size > max_bytes:
        raise AppError(
            f"Export artifact exceeds maximum size of {max_bytes} bytes.",
            code="EXPORT_LIMIT_EXCEEDED",
            status_code=422,
        )
    return total_rows, byte_size, checksum
