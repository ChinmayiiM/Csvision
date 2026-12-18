"""Unit tests verifying export safety, formula neutralization, CSV, XLSX, chart PNG & PDF."""

from __future__ import annotations

import csv
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from app.core.exceptions import AppError
from app.services.export_chart_renderer import render_widget_chart_png
from app.services.export_csv_renderer import render_structured_sections_to_csv_file
from app.services.export_pdf_renderer import render_pdf_report_file
from app.services.export_safety import (
    format_csv_cell,
    normalize_xlsx_cell_value,
    safe_download_filename,
    unique_sheet_name,
)
from app.services.export_xlsx_renderer import render_workbook_sections_to_xlsx_file
from openpyxl import load_workbook


def test_csv_formula_safety_leading_zeros_unicode_and_numeric_preservation(
    tmp_path: Path,
) -> None:
    # Neutralize formula triggers on strings while preserving genuine numbers
    assert format_csv_cell("=CMD|'/C calc'!A0") == "'=CMD|'/C calc'!A0"
    assert format_csv_cell("+1+1") == "'+1+1"
    assert format_csv_cell("-2+3") == "'-2+3"
    assert format_csv_cell("@SUM(1,2)") == "'@SUM(1,2)"
    assert format_csv_cell("\t=1") == "'\t=1"
    assert format_csv_cell("\r=1") == "'\r=1"
    assert format_csv_cell("  =1") == "'  =1"

    # Negative numbers, decimals, leading-zero strings, booleans, dates & Unicode preserved cleanly
    assert format_csv_cell(-42.5) == "-42.5"
    assert format_csv_cell(Decimal("-19.05")) == "-19.05"
    assert format_csv_cell("00123") == "00123"
    assert format_csv_cell(True) == "true"
    assert format_csv_cell(date(2025, 3, 15)) == "2025-03-15"
    assert format_csv_cell(datetime(2025, 3, 15, 10, 30, 0)) == "2025-03-15T10:30:00"
    assert format_csv_cell('Café "Alpha", €100\nLine2') == 'Café "Alpha", €100\nLine2'

    csv_out = tmp_path / "sections.csv"
    render_structured_sections_to_csv_file(
        csv_out,
        title="Safety CSV Test",
        sections=[
            {
                "title": "Sample Table",
                "headers": ["id", "formula", "amount", "note"],
                "rows": [["00042", "=1+1", Decimal("-15.75"), 'A, "B"\nC']],
            }
        ],
        max_bytes=1_000_000,
    )
    parsed = list(csv.reader(csv_out.open("r", encoding="utf-8", newline="")))
    assert ["00042", "'=1+1", "-15.75", 'A, "B"\nC'] in parsed


def test_xlsx_formatting_freeze_panes_autofilter_sheet_names_and_safety(tmp_path: Path) -> None:
    seen: set[str] = set()
    s1 = unique_sheet_name("Very:Long/Sheet?Name*Exceeding[31]Chars", seen)
    s2 = unique_sheet_name("Very:Long/Sheet?Name*Exceeding[31]Chars", seen)
    assert len(s1) <= 31 and len(s2) <= 31 and s1 != s2
    assert safe_download_filename("../evil/name?.xlsx", "fallback", "csv") == "name.csv"

    val_s, fmt_s, is_str = normalize_xlsx_cell_value("00987")
    assert val_s == "00987" and fmt_s == "@" and is_str is True
    val_f, fmt_f, is_fstr = normalize_xlsx_cell_value('=HYPERLINK("http://bad")')
    assert val_f.startswith("'") and is_fstr is True

    xlsx_out = tmp_path / "report.xlsx"
    rows, byte_size, sha = render_workbook_sections_to_xlsx_file(
        xlsx_out,
        sheets=[
            {"title": "Empty Ignored Sheet", "rows": []},
            {"title": "Summary Metadata", "key_values": [("Dashboard", "Ops Metrics"), ("Rev", 2)]},
            {
                "title": "Metric Breakdown",
                "headers": ["Record ID", "Category", "Total", "As Of", "Formula"],
                "rows": [
                    ["00123", "Alpha", 1234.56, date(2025, 4, 1), "=1+1"],
                    ["00124", "Beta", -99.5, date(2025, 4, 2), "@SUM(A1)"],
                ],
            },
        ],
        max_sheets=10,
        max_rows_per_sheet=1000,
        max_bytes=2_000_000,
    )
    assert rows == 4
    assert byte_size > 1000 and len(sha) == 64

    wb = load_workbook(xlsx_out)
    assert wb.sheetnames == ["Summary Metadata", "Metric Breakdown"]
    ws = wb["Metric Breakdown"]
    assert ws.freeze_panes == "A2"
    assert ws.auto_filter.ref == "A1:E3"
    assert ws["A1"].font.bold is True
    assert ws["A2"].value == "00123"
    assert ws["A2"].data_type == "s"
    assert ws["C2"].value == 1234.56
    assert ws["E2"].value == "'=1+1"
    assert ws.column_dimensions["A"].width >= 12


def test_chart_png_renderer_and_paginated_pdf_with_bounds(tmp_path: Path) -> None:
    png_bar = render_widget_chart_png(
        title="Category Totals",
        chart_type="bar",
        widget_data={"labels": ["North", "South"], "series": [{"name": "Total", "data": [10, 20]}]},
    )
    png_scatter = render_widget_chart_png(
        title="Correlation",
        chart_type="scatter",
        widget_data={
            "rows": [{"x": 1.0, "y": 2.0}, {"x": 2.0, "y": 4.1}],
            "data_schema": {"x_column": "a", "y_column": "b"},
        },
    )
    png_heat = render_widget_chart_png(
        title="Heatmap",
        chart_type="heatmap",
        widget_data={"rows": [{"row": "a", "column": "b", "value": 0.85}]},
    )
    png_empty = render_widget_chart_png(title="Empty", chart_type="line", widget_data={})
    assert png_bar is not None and png_bar.getvalue().startswith(b"\x89PNG")
    assert png_scatter is not None and png_scatter.getvalue().startswith(b"\x89PNG")
    assert png_heat is not None and png_heat.getvalue().startswith(b"\x89PNG")
    assert png_empty is None

    pdf_out = tmp_path / "dash.pdf"
    rows, byte_size, _ = render_pdf_report_file(
        pdf_out,
        title="Executive Multi-Page Report",
        subtitle="Deterministic Export Check",
        metadata_rows=[("Source", "Test v1"), ("Checksum", "abc123")],
        sections=[
            {"title": "Primary KPI", "kpi_label": "SUM (amount)", "kpi_value": "420.50"},
            {"title": "Visual Breakdown", "chart_png": png_bar, "page_break": True},
            {
                "title": "Summary Rows",
                "headers": ["Name", "Value"],
                "rows": [[f"Item {i}", i] for i in range(40)],
            },
        ],
        orientation="landscape",
        page_size="a4",
        max_pages=10,
        max_table_rows=100,
    )
    assert rows == 40
    assert pdf_out.read_bytes().startswith(b"%PDF-")

    # Enforce strict PDF page limit cleanly
    with pytest.raises(AppError) as exc_info:
        render_pdf_report_file(
            tmp_path / "too_many.pdf",
            title="Too Long PDF",
            sections=[
                {"title": f"Sec {i}", "page_break": i > 0, "text_body": "Content"} for i in range(5)
            ],
            max_pages=2,
        )
    assert exc_info.value.code == "EXPORT_LIMIT_EXCEEDED"
