"""Paginated corporate PDF report renderer backed by ReportLab."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, letter
from reportlab.lib.pagesizes import landscape as rl_landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import (
    Image,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.core.exceptions import AppError
from app.services.export_safety import compute_file_sha256_and_size


class _NumberedFooterCanvas(rl_canvas.Canvas):
    """Canvas collecting saved page states to draw running headers and 'Page X of Y' footers."""

    def __init__(
        self, *args: Any, report_title: str, generated_utc: str, max_pages: int, **kwargs: Any
    ) -> None:
        super().__init__(*args, **kwargs)
        self._saved_page_states: list[dict[str, Any]] = []
        self._report_title = report_title[:80]
        self._generated_utc = generated_utc
        self._max_pages = max_pages

    def showPage(self) -> None:  # noqa: N802
        self._saved_page_states.append(dict(self.__dict__))
        if len(self._saved_page_states) > self._max_pages:
            raise AppError(
                f"PDF output exceeded maximum page limit of {self._max_pages} pages.",
                code="EXPORT_LIMIT_EXCEEDED",
                status_code=422,
            )
        self._startPage()

    def save(self) -> None:
        total_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self._draw_chrome(total_pages)
            super().showPage()
        super().save()

    def _draw_chrome(self, page_count: int) -> None:
        width, height = self._pagesize
        self.saveState()
        self.setFont("Helvetica", 8)
        self.setFillColor(colors.HexColor("#64748B"))
        self.drawString(0.6 * inch, height - 0.4 * inch, self._report_title)
        self.drawRightString(width - 0.6 * inch, height - 0.4 * inch, self._generated_utc)
        self.setStrokeColor(colors.HexColor("#E2E8F0"))
        self.line(0.6 * inch, height - 0.47 * inch, width - 0.6 * inch, height - 0.47 * inch)
        self.line(0.6 * inch, 0.52 * inch, width - 0.6 * inch, 0.52 * inch)
        self.drawString(
            0.6 * inch,
            0.35 * inch,
            "Csvision – Multi-Project CSV & Workflow Platform — Deterministic Report Output",
        )
        self.drawRightString(
            width - 0.6 * inch, 0.35 * inch, f"Page {self._pageNumber} of {page_count}"
        )
        self.restoreState()


def _cell_para(value: Any, style: ParagraphStyle, max_len: int = 160) -> Paragraph:
    text = "" if value is None else str(value)
    if len(text) > max_len:
        text = f"{text[: max_len - 3]}..."
    return Paragraph(escape(text), style)


def render_pdf_report_file(
    output_path: Path,
    *,
    title: str,
    subtitle: str | None = None,
    metadata_rows: list[tuple[str, Any]] | None = None,
    sections: list[dict[str, Any]],
    orientation: str = "portrait",
    page_size: str = "letter",
    max_pages: int = 25,
    max_table_rows: int = 250,
    max_bytes: int = 50 * 1024 * 1024,
) -> tuple[int, int, str]:
    """Compile a paginated ReportLab PDF containing tables, KPI cards, quality & chart images."""
    base_size = A4 if page_size == "a4" else letter
    dims = rl_landscape(base_size) if orientation == "landscape" else base_size
    printable_w = dims[0] - 1.2 * inch
    generated_utc = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "ReportTitle",
        parent=styles["Title"],
        fontSize=18,
        textColor=colors.HexColor("#0F172A"),
        spaceAfter=4,
    )
    subtitle_style = ParagraphStyle(
        "ReportSub",
        parent=styles["Normal"],
        fontSize=10,
        textColor=colors.HexColor("#475569"),
        spaceAfter=10,
    )
    sec_heading = ParagraphStyle(
        "SectionHeading",
        parent=styles["Heading2"],
        fontSize=12,
        textColor=colors.HexColor("#1E293B"),
        spaceBefore=10,
        spaceAfter=6,
    )
    body_style = ParagraphStyle(
        "ReportBody",
        parent=styles["Normal"],
        fontSize=9,
        textColor=colors.HexColor("#1E293B"),
        leading=12,
    )
    cell_style = ParagraphStyle(
        "TableCell",
        parent=styles["Normal"],
        fontSize=8,
        textColor=colors.HexColor("#0F172A"),
        leading=10,
    )
    hdr_cell_style = ParagraphStyle(
        "TableHdr",
        parent=styles["Normal"],
        fontSize=8,
        fontName="Helvetica-Bold",
        textColor=colors.white,
        leading=10,
    )

    story: list[Any] = [Paragraph(escape(title), title_style)]
    if subtitle:
        story.append(Paragraph(escape(subtitle), subtitle_style))

    if metadata_rows:
        meta_table_rows = [
            [
                _cell_para(k, hdr_cell_style if idx == 0 else cell_style),
                _cell_para(v, cell_style, 200),
            ]
            for idx, (k, v) in enumerate(metadata_rows)
        ]
        # Format cleanly as 2-column key-value grid
        formatted_meta = [
            [Paragraph(f"<b>{escape(str(k))}</b>", cell_style), _cell_para(v, cell_style, 220)]
            for k, v in metadata_rows
        ]
        mt = Table(formatted_meta, colWidths=[printable_w * 0.28, printable_w * 0.72])
        mt.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F8FAFC")),
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                    ("LEFTPADDING", (0, 0), (-1, -1), 6),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ]
            )
        )
        story.extend([mt, Spacer(1, 12)])
        del meta_table_rows

    total_rendered_rows = 0
    for sec in sections:
        if sec.get("page_break"):
            story.append(PageBreak())

        sec_flow: list[Any] = [Paragraph(escape(str(sec.get("title", "Section"))), sec_heading)]
        if sec.get("description"):
            sec_flow.append(Paragraph(escape(str(sec["description"])), body_style))
            sec_flow.append(Spacer(1, 4))

        if sec.get("kpi_value") is not None:
            k_lbl = escape(str(sec.get("kpi_label", "Metric")))
            k_val = escape(str(sec["kpi_value"]))
            kpi_text = f"<b>{k_lbl}:</b> {k_val}"
            sec_flow.append(
                Paragraph(
                    kpi_text,
                    ParagraphStyle(
                        "KPI",
                        parent=styles["Normal"],
                        fontSize=14,
                        textColor=colors.HexColor("#1D4ED8"),
                        spaceAfter=6,
                    ),
                )
            )

        if sec.get("text_body"):
            sec_flow.append(Paragraph(escape(str(sec["text_body"])), body_style))
            sec_flow.append(Spacer(1, 6))

        if sec.get("chart_png") is not None:
            chart_buf = sec["chart_png"]
            chart_buf.seek(0)
            img = Image(chart_buf, width=min(printable_w, 6.4 * inch), height=2.9 * inch)
            sec_flow.extend([img, Spacer(1, 8)])

        headers = list(sec.get("headers") or [])
        rows = list(sec.get("rows") or [])
        if headers:
            if len(rows) > max_table_rows:
                raise AppError(
                    f"PDF section row count ({len(rows)}) exceeds maximum of {max_table_rows}.",
                    code="EXPORT_LIMIT_EXCEEDED",
                    status_code=422,
                )
            col_count = len(headers)
            col_w = printable_w / max(col_count, 1)
            table_data = [[_cell_para(h, hdr_cell_style, 80) for h in headers]]
            for r in rows:
                table_data.append([_cell_para(v, cell_style, 140) for v in r[:col_count]])
                total_rendered_rows += 1
            if not rows:
                table_data.append(
                    [_cell_para("No matching rows.", cell_style)]
                    + [_cell_para("", cell_style)] * max(0, col_count - 1)
                )
            tbl = Table(table_data, colWidths=[col_w] * col_count, repeatRows=1)
            tbl.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1E293B")),
                        (
                            "ROWBACKGROUNDS",
                            (0, 1),
                            (-1, -1),
                            [colors.white, colors.HexColor("#F8FAFC")],
                        ),
                        ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#CBD5E1")),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("TOPPADDING", (0, 0), (-1, -1), 4),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                        ("LEFTPADDING", (0, 0), (-1, -1), 4),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                    ]
                )
            )
            sec_flow.extend([tbl, Spacer(1, 8)])

        if sec.get("warnings"):
            warn_str = "; ".join(str(w) for w in sec["warnings"][:5])
            sec_flow.append(
                Paragraph(
                    f"<i>Warnings: {escape(warn_str)}</i>",
                    ParagraphStyle(
                        "Warn", parent=body_style, fontSize=8, textColor=colors.HexColor("#B45309")
                    ),
                )
            )

        if len(sec_flow) <= 4 and not sec.get("headers"):
            story.append(KeepTogether(sec_flow))
        else:
            story.extend(sec_flow)
        story.append(Spacer(1, 6))

    doc = SimpleDocTemplate(
        str(output_path),
        pagesize=dims,
        leftMargin=0.6 * inch,
        rightMargin=0.6 * inch,
        topMargin=0.65 * inch,
        bottomMargin=0.68 * inch,
        title=title[:150],
    )
    doc.build(
        story,
        canvasmaker=lambda *args, **kwargs: _NumberedFooterCanvas(
            *args,
            report_title=title,
            generated_utc=generated_utc,
            max_pages=max_pages,
            **kwargs,
        ),
    )

    checksum, byte_size = compute_file_sha256_and_size(output_path)
    if byte_size > max_bytes:
        raise AppError(
            f"PDF artifact exceeds maximum size of {max_bytes} bytes.",
            code="EXPORT_LIMIT_EXCEEDED",
            status_code=422,
        )
    return total_rendered_rows, byte_size, checksum
