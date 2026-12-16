"""Orchestration for bounded dataset exports, dashboard exports, job queue & safety."""

from __future__ import annotations

import logging
import tempfile
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.exceptions import (
    AppError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    StorageObjectNotFoundError,
)
from app.core.runtime_status import RuntimeStatusRegistry, get_default_runtime_status
from app.models.dashboard import Dashboard
from app.models.enums import (
    ChartType,
    DashboardStatus,
    ExportFormat,
    ExportJobStatus,
    ExportSourceType,
    ProjectRole,
    ReportAuditEventType,
    WidgetType,
)
from app.models.export_job import ExportJob
from app.models.report_audit_event import ReportAuditEvent
from app.repositories.dashboard_repository import DashboardRepository
from app.repositories.export_repository import ExportRepository
from app.schemas.analytics import FilterGroup
from app.schemas.export_report import DashboardExportRequest, DatasetExportRequest
from app.services.analytical_report_service import build_analytical_report_sections
from app.services.analytics_source import (
    ResolvedAnalyticalSource,
    inspect_parquet_descriptors,
    resolve_analytical_source,
)
from app.services.dashboard_data_service import execute_widget_data
from app.services.export_chart_renderer import render_widget_chart_png
from app.services.export_csv_renderer import (
    render_duckdb_query_to_csv_file,
    render_structured_sections_to_csv_file,
)
from app.services.export_pdf_renderer import render_pdf_report_file
from app.services.export_safety import (
    canonical_config_hash,
    compute_file_sha256_and_size,
    safe_download_filename,
)
from app.services.export_xlsx_renderer import (
    render_duckdb_query_to_xlsx_file,
    render_workbook_sections_to_xlsx_file,
)
from app.services.filter_service import compile_filter_group
from app.services.permission_service import ActorIdentity, ProjectAccessContext, ProjectPermission
from app.services.scoping_service import resolve_project_access
from app.storage.base import StorageBackend, build_tenant_storage_key
from app.utils.duckdb_helpers import (
    duckdb_connection,
    execute_duckdb_fetchall,
    materialized_storage_file,
    quote_ident,
    validate_columns_exist,
)

logger = logging.getLogger(__name__)

_CONTENT_TYPES: dict[ExportFormat, str] = {
    ExportFormat.CSV: "text/csv; charset=utf-8",
    ExportFormat.XLSX: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ExportFormat.PDF: "application/pdf",
}


def _assert_source_checksums(storage: StorageBackend, source: ResolvedAnalyticalSource) -> None:
    """Verify raw & analytical artifacts still exist and match recorded SHA-256 digests."""
    if not storage.exists(source.version.raw_storage_key) or not storage.exists(source.storage_key):
        raise AppError(
            "Requested export source artifact is unavailable in storage.",
            code="EXPORT_SOURCE_UNAVAILABLE",
            status_code=409,
        )
    raw_meta = storage.get_metadata(source.version.raw_storage_key)
    if raw_meta.sha256 != source.version.checksum_sha256:
        raise AppError(
            "Raw dataset artifact failed SHA-256 integrity verification.",
            code="EXPORT_SOURCE_CHECKSUM_MISMATCH",
            status_code=409,
        )
    if source.cleaning_run is not None:
        clean_meta = storage.get_metadata(source.storage_key)
        if (
            source.cleaning_run.output_checksum_sha256
            and clean_meta.sha256 != source.cleaning_run.output_checksum_sha256
        ):
            raise AppError(
                "Cleaned artifact failed SHA-256 integrity verification.",
                code="EXPORT_SOURCE_CHECKSUM_MISMATCH",
                status_code=409,
            )


def _format_row_cap(fmt: ExportFormat, scope: str, settings: Settings) -> int:
    if fmt == ExportFormat.PDF:
        return settings.EXPORT_MAX_PDF_ROWS
    if fmt == ExportFormat.XLSX:
        return settings.EXPORT_MAX_XLSX_ROWS
    return settings.EXPORT_MAX_ROWS


def _build_dashboard_render_data(
    db: Session,
    actor: ActorIdentity | None,
    settings: Settings,
    storage: StorageBackend,
    *,
    dashboard_id: uuid.UUID,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    dashboard_title: str,
    dashboard_description: str | None,
    snapshot_label: str,
    revision_id: uuid.UUID | None,
    revision_number: int | None,
    draft_version_number: int | None,
    default_filters: list[dict[str, Any]],
    widgets_snapshot: list[dict[str, Any]],
    export_format: ExportFormat,
    widget_ids: list[uuid.UUID] | None,
    dashboard_filter_overrides: dict[str, Any],
    runtime_filters: FilterGroup | None,
    include_descriptions: bool,
    strict_format_compatibility: bool,
    verified_share_scope: tuple[uuid.UUID, uuid.UUID] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[tuple[str, Any]], int, list[str]]:
    """Execute visible widgets via Phase 6 dashboard_data_service cleanly for export rendering."""
    visible_widgets = [w for w in widgets_snapshot if bool(w.get("is_visible", True))]
    if widget_ids is not None:
        requested = [str(wid) for wid in widget_ids]
        by_id = {str(w["id"]): w for w in visible_widgets}
        all_by_id = {str(w["id"]): w for w in widgets_snapshot}
        selected: list[dict[str, Any]] = []
        for wid_str in requested:
            if wid_str not in all_by_id:
                raise NotFoundError(f"Widget '{wid_str}' not found in selected dashboard snapshot.")
            if wid_str not in by_id:
                raise ForbiddenError(f"Hidden widget '{wid_str}' cannot be exported.")
            selected.append(by_id[wid_str])
    else:
        selected = visible_widgets

    if len(selected) > settings.EXPORT_MAX_DASHBOARD_WIDGETS:
        raise AppError(
            f"Dashboard export cannot exceed {settings.EXPORT_MAX_DASHBOARD_WIDGETS} widgets.",
            code="EXPORT_LIMIT_EXCEEDED",
            status_code=422,
        )

    warnings: list[str] = []
    if export_format == ExportFormat.CSV and strict_format_compatibility:
        has_chart = any(str(w.get("widget_type")) == WidgetType.CHART.value for w in selected)
        if has_chart:
            raise AppError(
                "Strict CSV format requested on dashboard containing chart visualizations; "
                "use PDF or XLSX or disable strict_format_compatibility.",
                code="EXPORT_FORMAT_UNSUPPORTED",
                status_code=422,
            )

    kpi_rows: list[list[Any]] = []
    quality_rows: list[list[Any]] = []
    text_insights: list[list[Any]] = []
    pdf_sections: list[dict[str, Any]] = []
    xlsx_sheets: list[dict[str, Any]] = []
    csv_sections: list[dict[str, Any]] = []
    total_data_rows = 0

    meta_pairs: list[tuple[str, Any]] = [
        ("Dashboard", dashboard_title),
        ("Snapshot Mode", snapshot_label),
        ("Revision Number", revision_number if revision_number is not None else "Draft"),
        ("Revision ID", str(revision_id) if revision_id else "N/A"),
        ("Draft Version", draft_version_number if draft_version_number is not None else "N/A"),
        ("Widgets Exported", len(selected)),
        ("Export Format", export_format.value.upper()),
    ]
    if include_descriptions and dashboard_description:
        meta_pairs.insert(1, ("Description", dashboard_description))

    for w in selected:
        w_type = WidgetType(w["widget_type"])
        c_type = ChartType(w["chart_type"]) if w.get("chart_type") else None
        ds_id = uuid.UUID(str(w["dataset_id"])) if w.get("dataset_id") else None
        ver_id = uuid.UUID(str(w["dataset_version_id"])) if w.get("dataset_version_id") else None
        cr_id = uuid.UUID(str(w["cleaning_run_id"])) if w.get("cleaning_run_id") else None

        try:
            data = execute_widget_data(
                db,
                actor,
                settings,
                storage,
                dashboard_id=dashboard_id,
                widget_id=uuid.UUID(str(w["id"])),
                project_id=project_id,
                workspace_id=workspace_id,
                title=str(w["title"]),
                widget_type=w_type,
                chart_type=c_type,
                dataset_id=ds_id,
                dataset_version_id=ver_id,
                cleaning_run_id=cr_id,
                expected_source_checksum=w.get("expected_source_checksum"),
                configuration=dict(w.get("configuration") or {}),
                data_source_config=dict(w.get("data_source_config") or {}),
                dashboard_default_filters=default_filters,
                dashboard_filter_overrides=dashboard_filter_overrides,
                runtime_filters=runtime_filters,
                page=1,
                page_size=min(settings.DASHBOARD_MAX_TABLE_ROWS, settings.EXPORT_MAX_PDF_ROWS),
                use_cache=False,
                verified_share_scope=verified_share_scope,
            )
        except ConflictError as exc:
            code = (exc.details or {}).get("code") if isinstance(exc.details, dict) else None
            if code == "SOURCE_CHECKSUM_MISMATCH":
                raise AppError(
                    "Widget dataset source checksum changed since dashboard configuration.",
                    code="EXPORT_SOURCE_CHECKSUM_MISMATCH",
                    status_code=409,
                ) from exc
            raise AppError(
                exc.message,
                code="EXPORT_SOURCE_UNAVAILABLE",
                status_code=409,
            ) from exc
        except StorageObjectNotFoundError as exc:
            raise AppError(
                "One or more underlying widget dataset artifacts could not be located.",
                code="EXPORT_SOURCE_UNAVAILABLE",
                status_code=409,
            ) from exc

        w_desc = w.get("description") if include_descriptions else None
        w_warns = list(data.get("warnings") or [])
        warnings.extend(w_warns)

        if w_type == WidgetType.KPI:
            val = data["values"][0] if data.get("values") else None
            meta = data.get("metadata") or {}
            kpi_rows.append(
                [
                    w["title"],
                    meta.get("column"),
                    meta.get("function"),
                    val,
                    meta.get("matched_rows"),
                ]
            )
            pdf_sections.append(
                {
                    "title": str(w["title"]),
                    "description": w_desc,
                    "kpi_label": (
                        f"{meta.get('function', 'Metric')} ({meta.get('column') or 'rows'})"
                    ),
                    "kpi_value": val if val is not None else "N/A",
                    "warnings": w_warns,
                }
            )
            csv_sections.append(
                {
                    "title": f"KPI: {w['title']}",
                    "headers": ["Title", "Column", "Function", "Value", "Matched Rows"],
                    "rows": [kpi_rows[-1]],
                }
            )
            total_data_rows += 1

        elif w_type == WidgetType.TEXT:
            txt = (data.get("metadata") or {}).get("content", "")
            text_insights.append([w["title"], txt])
            pdf_sections.append(
                {
                    "title": str(w["title"]),
                    "description": w_desc,
                    "text_body": txt or "(Empty text widget)",
                    "warnings": w_warns,
                }
            )
            csv_sections.append(
                {
                    "title": f"Insight: {w['title']}",
                    "headers": ["Title", "Content"],
                    "rows": [[w["title"], txt]],
                }
            )
            total_data_rows += 1

        elif w_type == WidgetType.QUALITY:
            issues = list(data.get("rows") or [])
            for iss in issues:
                quality_rows.append(
                    [
                        w["title"],
                        iss.get("issue_code"),
                        iss.get("severity"),
                        iss.get("column_name"),
                        iss.get("affected_row_count"),
                        iss.get("affected_percentage"),
                        iss.get("description"),
                    ]
                )
            hdrs = [
                "Issue Code",
                "Severity",
                "Column",
                "Affected Rows",
                "Affected %",
                "Description",
            ]
            q_rows = [
                [
                    i.get("issue_code"),
                    i.get("severity"),
                    i.get("column_name"),
                    i.get("affected_row_count"),
                    i.get("affected_percentage"),
                    i.get("description"),
                ]
                for i in issues
            ]
            pdf_sections.append(
                {
                    "title": f"Data Quality: {w['title']}",
                    "description": w_desc,
                    "headers": hdrs,
                    "rows": q_rows,
                    "warnings": w_warns,
                }
            )
            csv_sections.append(
                {"title": f"Quality: {w['title']}", "headers": hdrs, "rows": q_rows}
            )
            total_data_rows += max(1, len(q_rows))

        elif w_type == WidgetType.TABLE:
            fields = [
                str(f.get("name")) for f in ((data.get("data_schema") or {}).get("fields") or [])
            ]
            raw_rows = list(data.get("rows") or [])
            if not fields and raw_rows:
                fields = list(raw_rows[0].keys())
            t_rows = [[r.get(f) for f in fields] for r in raw_rows]
            pdf_rows = t_rows[: settings.EXPORT_MAX_PDF_ROWS]
            if len(t_rows) > len(pdf_rows):
                w_warns.append(f"PDF table truncated to {settings.EXPORT_MAX_PDF_ROWS} rows.")
            pdf_sections.append(
                {
                    "title": str(w["title"]),
                    "description": w_desc,
                    "headers": fields,
                    "rows": pdf_rows,
                    "warnings": w_warns,
                }
            )
            if fields:
                xlsx_sheets.append(
                    {"title": f"Table - {w['title']}", "headers": fields, "rows": t_rows}
                )
                csv_sections.append(
                    {"title": f"Table: {w['title']}", "headers": fields, "rows": t_rows}
                )
            total_data_rows += len(t_rows)

        else:
            # Chart widgets: bar, line, area, pie, donut, histogram, scatter, heatmap
            ct_str = c_type.value if c_type else "bar"
            png = (
                render_widget_chart_png(
                    title=str(w["title"]),
                    chart_type=ct_str,
                    widget_data=data,
                    max_points=settings.EXPORT_MAX_CHART_POINTS,
                )
                if export_format == ExportFormat.PDF
                else None
            )
            chart_headers, chart_rows = _tabularize_chart_data(
                ct_str, data, settings.EXPORT_MAX_CHART_POINTS
            )
            pdf_sections.append(
                {
                    "title": f"{w['title']} ({ct_str.title()} Chart)",
                    "description": w_desc,
                    "chart_png": png,
                    "headers": chart_headers if not png else [],
                    "rows": chart_rows[:40] if not png else [],
                    "warnings": w_warns,
                }
            )
            if chart_rows:
                xlsx_sheets.append(
                    {"title": f"Chart - {w['title']}", "headers": chart_headers, "rows": chart_rows}
                )
                csv_sections.append(
                    {
                        "title": f"Chart ({ct_str}): {w['title']}",
                        "headers": chart_headers,
                        "rows": chart_rows,
                    }
                )
            total_data_rows += max(1, len(chart_rows))

    # Prepend clean consolidated overview sheets for XLSX
    ordered_xlsx: list[dict[str, Any]] = []
    ordered_xlsx.append({"title": "Dashboard Summary", "key_values": meta_pairs})
    if kpi_rows:
        ordered_xlsx.append(
            {
                "title": "KPI Values",
                "headers": ["KPI Title", "Column", "Function", "Value", "Matched Rows"],
                "rows": kpi_rows,
            }
        )
    if text_insights:
        ordered_xlsx.append(
            {"title": "Text Insights", "headers": ["Title", "Content"], "rows": text_insights}
        )
    ordered_xlsx.extend(xlsx_sheets)
    if quality_rows:
        ordered_xlsx.append(
            {
                "title": "Data Quality",
                "headers": [
                    "Widget",
                    "Issue Code",
                    "Severity",
                    "Column",
                    "Affected Rows",
                    "Affected %",
                    "Description",
                ],
                "rows": quality_rows,
            }
        )
    if warnings:
        ordered_xlsx.append(
            {
                "title": "Report Metadata",
                "key_values": meta_pairs,
                "headers": ["Warning"],
                "rows": [[w] for w in dict.fromkeys(warnings)],
            }
        )

    if export_format == ExportFormat.CSV and any(
        str(w.get("widget_type")) == WidgetType.CHART.value for w in selected
    ):
        warnings.append("Dashboard charts were flattened to tabular series rows for CSV output.")

    return (
        pdf_sections,
        ordered_xlsx,
        meta_pairs,
        total_data_rows,
        warnings if export_format != ExportFormat.CSV else [*warnings, *[str(s) for s in []]],
    )


def _tabularize_chart_data(
    chart_type: str, data: dict[str, Any], max_points: int
) -> tuple[list[str], list[list[Any]]]:
    rows = list(data.get("rows") or [])
    if chart_type == "scatter":
        pts = rows[:max_points]
        return ["x", "y", "group"], [[p.get("x"), p.get("y"), p.get("group")] for p in pts]
    if chart_type == "heatmap":
        cells = rows[:max_points]
        return ["row", "column", "value"], [
            [c.get("row"), c.get("column"), c.get("value")] for c in cells
        ]

    labels = list(data.get("labels") or [])[:max_points]
    series = [s for s in (data.get("series") or []) if isinstance(s.get("data"), list)]
    headers = ["label", *[str(s.get("name", f"series_{i + 1}")) for i, s in enumerate(series)]]
    table_rows: list[list[Any]] = []
    for idx, lbl in enumerate(labels):
        row = [lbl]
        for s in series:
            sdata = s.get("data") or []
            row.append(sdata[idx] if idx < len(sdata) else None)
        table_rows.append(row)
    return headers, table_rows


class ExportService:
    """Service coordinating dataset, analytical & dashboard exports, job queue & retention."""

    @staticmethod
    def preview_dataset_export(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dataset_id: uuid.UUID,
        request: DatasetExportRequest,
    ) -> dict[str, Any]:
        req_perm = (
            ProjectPermission.UPLOAD_DATASET
            if request.export_scope == "raw_original"
            else ProjectPermission.EXPORT_REPORT
        )
        source = resolve_analytical_source(
            db,
            actor,
            storage,
            dataset_id=dataset_id,
            version_id=request.version_id,
            cleaning_run_id=request.cleaning_run_id,
            permission=req_perm,
        )
        if request.export_scope == "raw_original":
            resolve_project_access(
                db,
                actor,
                source.project_id,
                expected_workspace_id=source.workspace_id,
                permission=ProjectPermission.EXPORT_REPORT,
            )

        _assert_source_checksums(storage, source)

        warnings: list[str] = []
        errors: list[str] = []
        if request.export_scope == "raw_original":
            raw_meta = storage.get_metadata(source.version.raw_storage_key)
            est_rows = int(source.version.row_count or 0)
            can_sync = (
                est_rows <= settings.EXPORT_MAX_SYNC_ROWS
                and raw_meta.size_bytes <= settings.EXPORT_MAX_BYTES
            )
            return {
                "dataset_id": source.dataset.id,
                "version_id": source.version.id,
                "cleaning_run_id": None,
                "source_kind": "raw_original_csv",
                "source_checksum_sha256": source.version.checksum_sha256,
                "export_scope": request.export_scope,
                "report_type": None,
                "export_format": request.export_format,
                "selected_columns": [
                    str(c.get("name")) for c in source.schema_columns_raw if "name" in c
                ],
                "filter_summary": {"filter_rules_applied": 0},
                "estimated_row_count": est_rows,
                "estimated_size_bytes": raw_meta.size_bytes,
                "can_run_synchronously": can_sync,
                "recommended_execution_mode": "synchronous" if can_sync else "background_local",
                "valid": raw_meta.size_bytes <= settings.EXPORT_MAX_BYTES,
                "warnings": warnings,
                "errors": errors,
            }

        if request.export_scope == "analytical_report":
            assert request.analytical_report is not None
            _, sections, est_rows = build_analytical_report_sections(
                db,
                actor,
                settings,
                storage,
                source=source,
                spec=request.analytical_report,
                filters=request.filters,
            )
            est_bytes = max(2048, est_rows * 256)
            return {
                "dataset_id": source.dataset.id,
                "version_id": source.version.id,
                "cleaning_run_id": request.cleaning_run_id,
                "source_kind": source.source_kind,
                "source_checksum_sha256": source.source_checksum_sha256,
                "export_scope": request.export_scope,
                "report_type": request.analytical_report.report_type,
                "export_format": request.export_format,
                "selected_columns": [],
                "filter_summary": {"filters_configured": request.filters is not None},
                "estimated_row_count": est_rows,
                "estimated_size_bytes": est_bytes,
                "can_run_synchronously": True,
                "recommended_execution_mode": "synchronous",
                "valid": True,
                "warnings": warnings,
                "errors": errors,
            }

        # dataset_rows preview
        with (
            materialized_storage_file(
                storage, source.storage_key, settings.CSV_TEMP_DIR
            ) as parquet_path,
            duckdb_connection(settings.CSV_TEMP_DIR) as conn,
        ):
            descriptors, by_name = inspect_parquet_descriptors(
                conn, parquet_path, source.schema_columns_raw
            )
            cols = list(request.selected_columns or [d.name for d in descriptors])
            validate_columns_exist(cols, by_name.keys())
            if request.sort_by:
                validate_columns_exist([request.sort_by], by_name.keys())
            where_sql, filter_params, rule_count = compile_filter_group(
                request.filters, by_name, settings
            )
            cnt = execute_duckdb_fetchall(
                conn,
                f"SELECT COUNT(*) FROM read_parquet(?) WHERE {where_sql}",  # noqa: S608
                [str(parquet_path), *filter_params],
                timeout_seconds=settings.EXPORT_EXECUTION_TIMEOUT_SECONDS,
            )[0][0]
            matched_rows = int(cnt or 0)

        target_rows = min(matched_rows, request.limit) if request.limit else matched_rows
        cap = _format_row_cap(request.export_format, request.export_scope, settings)
        if target_rows > cap:
            errors.append(
                f"Estimated export row count ({target_rows}) exceeds limit of {cap} for "
                f"{request.export_format.value.upper()}."
            )
        est_bytes = max(512, target_rows * max(len(cols), 1) * 24)
        can_sync = (
            target_rows <= settings.EXPORT_MAX_SYNC_ROWS and est_bytes <= settings.EXPORT_MAX_BYTES
        )
        if not can_sync and not errors:
            warnings.append(
                f"Estimated rows ({target_rows}) exceed synchronous threshold "
                f"({settings.EXPORT_MAX_SYNC_ROWS}); export will queue asynchronously."
            )

        return {
            "dataset_id": source.dataset.id,
            "version_id": source.version.id,
            "cleaning_run_id": request.cleaning_run_id,
            "source_kind": source.source_kind,
            "source_checksum_sha256": source.source_checksum_sha256,
            "export_scope": request.export_scope,
            "report_type": None,
            "export_format": request.export_format,
            "selected_columns": cols,
            "filter_summary": {
                "filter_rules_applied": rule_count,
                "matched_rows": matched_rows,
            },
            "estimated_row_count": target_rows,
            "estimated_size_bytes": est_bytes,
            "can_run_synchronously": can_sync,
            "recommended_execution_mode": "synchronous" if can_sync else "background_local",
            "valid": len(errors) == 0,
            "warnings": warnings,
            "errors": errors,
        }

    @staticmethod
    def request_dataset_export(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dataset_id: uuid.UUID,
        request: DatasetExportRequest,
        background_tasks: BackgroundTasks | None = None,
        *,
        runtime_status: RuntimeStatusRegistry | None = None,
    ) -> tuple[ExportJob, bool]:
        """Validate, persist, and run (sync or background) a dataset/analytical export."""
        req_perm = (
            ProjectPermission.UPLOAD_DATASET
            if request.export_scope == "raw_original"
            else ProjectPermission.EXPORT_REPORT
        )
        source = resolve_analytical_source(
            db,
            actor,
            storage,
            dataset_id=dataset_id,
            version_id=request.version_id,
            cleaning_run_id=request.cleaning_run_id,
            permission=req_perm,
        )
        if request.export_scope == "raw_original":
            resolve_project_access(
                db,
                actor,
                source.project_id,
                expected_workspace_id=source.workspace_id,
                permission=ProjectPermission.EXPORT_REPORT,
            )
        _assert_source_checksums(storage, source)

        # Pre-flight validation for column names, filters, sorting & caps BEFORE job creation
        est_rows = int(source.version.row_count or 0)
        if request.export_scope == "dataset_rows":
            with (
                materialized_storage_file(
                    storage, source.storage_key, settings.CSV_TEMP_DIR
                ) as pq_path,
                duckdb_connection(settings.CSV_TEMP_DIR) as conn,
            ):
                descriptors, by_name = inspect_parquet_descriptors(
                    conn, pq_path, source.schema_columns_raw
                )
                cols = list(request.selected_columns or [d.name for d in descriptors])
                validate_columns_exist(cols, by_name.keys())
                if request.sort_by:
                    validate_columns_exist([request.sort_by], by_name.keys())
                where_sql, filter_params, _ = compile_filter_group(
                    request.filters, by_name, settings
                )
                matched = int(
                    execute_duckdb_fetchall(
                        conn,
                        f"SELECT COUNT(*) FROM read_parquet(?) WHERE {where_sql}",  # noqa: S608
                        [str(pq_path), *filter_params],
                        timeout_seconds=settings.EXPORT_EXECUTION_TIMEOUT_SECONDS,
                    )[0][0]
                    or 0
                )
            est_rows = min(matched, request.limit) if request.limit else matched
            cap = _format_row_cap(request.export_format, request.export_scope, settings)
            if est_rows > cap:
                raise AppError(
                    f"Export row count ({est_rows}) exceeds limit of {cap} for "
                    f"{request.export_format.value.upper()}.",
                    code="EXPORT_LIMIT_EXCEEDED",
                    status_code=422,
                )
        elif request.export_scope == "analytical_report":
            assert request.analytical_report is not None
            if request.analytical_report.report_type == "version_comparison":
                est_rows = 100
            else:
                est_rows = 50

        export_type = (
            ExportSourceType.DATASET_RAW
            if request.export_scope == "raw_original"
            else (
                ExportSourceType.DATASET_ANALYTICS
                if request.export_scope == "analytical_report"
                else ExportSourceType.DATASET_ROWS
            )
        )
        cfg_dict = request.model_dump(mode="json", exclude={"idempotency_key", "prefer_async"})
        cfg_hash = canonical_config_hash(
            {
                "project_id": str(source.project_id),
                "dataset_id": str(source.dataset.id),
                "version_id": str(source.version.id),
                "cleaning_run_id": str(request.cleaning_run_id)
                if request.cleaning_run_id
                else None,
                "source_checksum": (
                    source.version.checksum_sha256
                    if export_type == ExportSourceType.DATASET_RAW
                    else source.source_checksum_sha256
                ),
                "config": cfg_dict,
            }
        )

        if request.idempotency_key:
            existing = ExportRepository.get_idempotent_job(
                db,
                project_id=source.project_id,
                requested_by=actor.user_id,
                idempotency_key=request.idempotency_key,
            )
            if existing is not None:
                if existing.config_hash != cfg_hash:
                    raise ConflictError(
                        "Idempotency key already used with a different export configuration.",
                        details={"code": "IDEMPOTENCY_KEY_CONFLICT"},
                    )
                is_async = existing.status in (ExportJobStatus.PENDING, ExportJobStatus.PROCESSING)
                return existing, is_async

        if (
            ExportRepository.count_active_jobs_in_project(db, source.project_id)
            >= settings.EXPORT_JOB_CONCURRENCY_PER_PROJECT
        ):
            raise AppError(
                "Maximum concurrent export jobs reached for this project; retry once active "
                "exports complete.",
                code="EXPORT_LIMIT_EXCEEDED",
                status_code=429,
            )

        run_async = bool(
            request.prefer_async
            or (request.export_scope == "dataset_rows" and est_rows > settings.EXPORT_MAX_SYNC_ROWS)
        )
        ext = request.export_format.value
        out_name = safe_download_filename(
            request.report_title or source.dataset.name,
            f"dataset_v{source.version.version_number}",
            ext,
        )
        src_chk = (
            source.version.checksum_sha256
            if export_type == ExportSourceType.DATASET_RAW
            else source.source_checksum_sha256
        )

        job = ExportJob(
            id=uuid.uuid4(),
            workspace_id=source.workspace_id,
            project_id=source.project_id,
            requested_by=actor.user_id,
            export_type=export_type,
            report_type=(
                request.analytical_report.report_type
                if request.analytical_report
                else request.export_scope
            ),
            export_format=request.export_format,
            snapshot_mode=None,
            dataset_id=source.dataset.id,
            dataset_version_id=source.version.id,
            cleaning_run_id=request.cleaning_run_id,
            source_checksum_sha256=src_chk,
            config_hash=cfg_hash,
            idempotency_key=request.idempotency_key,
            report_title=request.report_title or source.dataset.name,
            request_config=cfg_dict,
            lineage_metadata={
                "workspace_id": str(source.workspace_id),
                "project_id": str(source.project_id),
                "dataset_id": str(source.dataset.id),
                "version_id": str(source.version.id),
                "version_number": source.version.version_number,
                "cleaning_run_id": str(request.cleaning_run_id)
                if request.cleaning_run_id
                else None,
                "source_kind": source.source_kind,
                "source_checksum_sha256": src_chk,
                "config_hash": cfg_hash,
            },
            execution_mode="background_local" if run_async else "synchronous",
            status=ExportJobStatus.PENDING,
            progress=0,
            output_filename=out_name,
            content_type=_CONTENT_TYPES[request.export_format],
        )
        try:
            ExportRepository.create_job(db, job)
            ExportRepository.create_audit_event(
                db,
                ReportAuditEvent(
                    id=uuid.uuid4(),
                    workspace_id=source.workspace_id,
                    project_id=source.project_id,
                    event_type=ReportAuditEventType.DATASET_EXPORT_REQUESTED,
                    status="success",
                    actor_id=actor.user_id,
                    export_job_id=job.id,
                    dataset_id=source.dataset.id,
                    dataset_version_id=source.version.id,
                    details_json={
                        "export_scope": request.export_scope,
                        "export_format": request.export_format.value,
                        "execution_mode": job.execution_mode,
                        "config_hash": cfg_hash,
                    },
                ),
            )
            db.commit()
            db.refresh(job)
        except IntegrityError as exc:
            db.rollback()
            raise ConflictError(
                "Duplicate or conflicting idempotent export request.",
                details={"code": "IDEMPOTENCY_KEY_CONFLICT"},
            ) from exc

        if run_async:
            if background_tasks is not None:
                bind = db.get_bind()
                target_engine = getattr(bind, "engine", bind)
                session_factory = sessionmaker(
                    bind=target_engine,
                    autoflush=False,
                    autocommit=False,
                    expire_on_commit=False,
                )
                background_tasks.add_task(
                    execute_export_job_background,
                    session_factory,
                    storage,
                    settings,
                    job.id,
                    actor,
                    runtime_status,
                )
            return job, True

        ExportService.execute_export_job(
            db, actor, settings, storage, job, runtime_status=runtime_status
        )
        db.refresh(job)
        return job, False

    @staticmethod
    def request_dashboard_export(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dashboard_id: uuid.UUID,
        request: DashboardExportRequest,
        background_tasks: BackgroundTasks | None = None,
        *,
        runtime_status: RuntimeStatusRegistry | None = None,
    ) -> tuple[ExportJob, bool]:
        """Validate snapshot permissions, pin exact revision state, and export a dashboard."""
        dashboard, ctx = resolve_dashboard_for_export(db, actor, dashboard_id)
        is_viewer = ctx.effective_project_role == ProjectRole.VIEWER

        if is_viewer and (
            request.snapshot == "draft"
            or dashboard.status != DashboardStatus.PUBLISHED
            or dashboard.published_revision_id is None
        ):
            raise ForbiddenError("Viewers may export only published dashboards.")

        use_published = is_viewer or request.snapshot == "published"
        snapshot_label = "published" if use_published else "draft"

        if use_published:
            if dashboard.published_revision_id is None:
                raise AppError(
                    "Dashboard has no published revision to export.",
                    code="EXPORT_SOURCE_UNAVAILABLE",
                    status_code=409,
                )
            rev = DashboardRepository.get_revision_by_id(
                db,
                workspace_id=dashboard.workspace_id,
                project_id=dashboard.project_id,
                dashboard_id=dashboard.id,
                revision_id=dashboard.published_revision_id,
            )
            if rev is None:
                raise AppError(
                    "Published dashboard revision snapshot could not be found.",
                    code="EXPORT_SOURCE_UNAVAILABLE",
                    status_code=409,
                )
            dash_title = rev.dashboard_name or dashboard.name
            dash_desc = rev.dashboard_description if rev.dashboard_name is not None else None
            pinned_widgets = list(rev.widgets_snapshot or [])
            default_filters = list(rev.default_filters or [])
            rev_id = rev.id
            rev_num = rev.revision_number
            draft_ver = None
        else:
            from app.services.dashboard_service import _snapshot_widget_dict

            dash_title = dashboard.name
            dash_desc = dashboard.description
            pinned_widgets = [_snapshot_widget_dict(w) for w in dashboard.widgets]
            default_filters = list(dashboard.default_filters or [])
            rev_id = None
            rev_num = None
            draft_ver = dashboard.version_number

        cfg_dict = request.model_dump(mode="json", exclude={"idempotency_key", "prefer_async"})
        cfg_hash = canonical_config_hash(
            {
                "dashboard_id": str(dashboard.id),
                "snapshot": snapshot_label,
                "revision_id": str(rev_id) if rev_id else None,
                "draft_version": draft_ver,
                "config": cfg_dict,
            }
        )

        if request.idempotency_key:
            existing = ExportRepository.get_idempotent_job(
                db,
                project_id=dashboard.project_id,
                requested_by=actor.user_id,
                idempotency_key=request.idempotency_key,
            )
            if existing is not None:
                if existing.config_hash != cfg_hash:
                    raise ConflictError(
                        "Idempotency key already used with a different export configuration.",
                        details={"code": "IDEMPOTENCY_KEY_CONFLICT"},
                    )
                is_async = existing.status in (ExportJobStatus.PENDING, ExportJobStatus.PROCESSING)
                return existing, is_async

        if (
            ExportRepository.count_active_jobs_in_project(db, dashboard.project_id)
            >= settings.EXPORT_JOB_CONCURRENCY_PER_PROJECT
        ):
            raise AppError(
                "Maximum concurrent export jobs reached for this project; retry shortly.",
                code="EXPORT_LIMIT_EXCEEDED",
                status_code=429,
            )

        out_name = safe_download_filename(
            request.report_title or dash_title,
            f"dashboard_{snapshot_label}",
            request.export_format.value,
        )
        run_async = bool(request.prefer_async)

        job = ExportJob(
            id=uuid.uuid4(),
            workspace_id=dashboard.workspace_id,
            project_id=dashboard.project_id,
            requested_by=actor.user_id,
            export_type=ExportSourceType.DASHBOARD,
            report_type=f"dashboard_{snapshot_label}",
            export_format=request.export_format,
            snapshot_mode=snapshot_label,
            dashboard_id=dashboard.id,
            dashboard_revision_id=rev_id,
            draft_version_number=draft_ver,
            config_hash=cfg_hash,
            idempotency_key=request.idempotency_key,
            report_title=request.report_title or dash_title,
            request_config={
                **cfg_dict,
                "_pinned_title": dash_title,
                "_pinned_description": dash_desc,
                "_pinned_default_filters": default_filters,
                "_pinned_widgets": pinned_widgets,
                "_pinned_revision_number": rev_num,
            },
            lineage_metadata={
                "workspace_id": str(dashboard.workspace_id),
                "project_id": str(dashboard.project_id),
                "dashboard_id": str(dashboard.id),
                "snapshot_mode": snapshot_label,
                "dashboard_revision_id": str(rev_id) if rev_id else None,
                "published_revision_number": rev_num,
                "draft_version_number": draft_ver,
                "widget_ids": [str(w["id"]) for w in pinned_widgets if w.get("is_visible", True)],
                "config_hash": cfg_hash,
            },
            execution_mode="background_local" if run_async else "synchronous",
            status=ExportJobStatus.PENDING,
            progress=0,
            output_filename=out_name,
            content_type=_CONTENT_TYPES[request.export_format],
        )
        ExportRepository.create_job(db, job)
        ExportRepository.create_audit_event(
            db,
            ReportAuditEvent(
                id=uuid.uuid4(),
                workspace_id=dashboard.workspace_id,
                project_id=dashboard.project_id,
                event_type=ReportAuditEventType.DASHBOARD_EXPORT_REQUESTED,
                status="success",
                actor_id=actor.user_id,
                export_job_id=job.id,
                dashboard_id=dashboard.id,
                dashboard_revision_id=rev_id,
                details_json={
                    "snapshot_mode": snapshot_label,
                    "export_format": request.export_format.value,
                    "config_hash": cfg_hash,
                },
            ),
        )
        db.commit()
        db.refresh(job)

        if run_async:
            if background_tasks is not None:
                bind = db.get_bind()
                target_engine = getattr(bind, "engine", bind)
                session_factory = sessionmaker(
                    bind=target_engine,
                    autoflush=False,
                    autocommit=False,
                    expire_on_commit=False,
                )
                background_tasks.add_task(
                    execute_export_job_background,
                    session_factory,
                    storage,
                    settings,
                    job.id,
                    actor,
                    runtime_status,
                )
            return job, True

        ExportService.execute_export_job(
            db, actor, settings, storage, job, runtime_status=runtime_status
        )
        db.refresh(job)
        return job, False

    @staticmethod
    def recover_stale_jobs(
        db: Session,
        settings: Settings,
        *,
        now: datetime | None = None,
        runtime_status: RuntimeStatusRegistry | None = None,
    ) -> int:
        """Mark orphaned PENDING/PROCESSING export jobs left by a crash/restart as FAILED."""
        rt = runtime_status or get_default_runtime_status()
        ref_now = now or datetime.now(UTC)
        cutoff = ref_now - timedelta(minutes=settings.EXPORT_STALE_JOB_MINUTES)
        stale_jobs = ExportRepository.list_stale_jobs(db, cutoff=cutoff, limit=100)
        if not stale_jobs:
            return 0

        recovered = 0
        for stale_job in stale_jobs:
            stale_job.status = ExportJobStatus.FAILED
            stale_job.error_code = "EXPORT_WORKER_INTERRUPTED"
            stale_job.error_message = (
                "Export execution was interrupted before completion. Submit a new export to retry."
            )
            stale_job.completed_at = ref_now
            fail_evt = (
                ReportAuditEventType.DASHBOARD_EXPORT_FAILED
                if stale_job.export_type == ExportSourceType.DASHBOARD
                else ReportAuditEventType.DATASET_EXPORT_FAILED
            )
            ExportRepository.create_audit_event(
                db,
                ReportAuditEvent(
                    id=uuid.uuid4(),
                    workspace_id=stale_job.workspace_id,
                    project_id=stale_job.project_id,
                    event_type=fail_evt,
                    status="failed",
                    actor_id=stale_job.requested_by,
                    export_job_id=stale_job.id,
                    dashboard_id=stale_job.dashboard_id,
                    dataset_id=stale_job.dataset_id,
                    dataset_version_id=stale_job.dataset_version_id,
                    details_json={
                        "error_code": "EXPORT_WORKER_INTERRUPTED",
                        "recovered_on_startup": True,
                    },
                ),
            )
            recovered += 1
        db.commit()
        rt.record_exports_recovered(recovered)
        logger.warning(
            "Recovered stale export jobs after restart",
            extra={
                "recovered_count": recovered,
                "stale_threshold_minutes": settings.EXPORT_STALE_JOB_MINUTES,
            },
        )
        return recovered

    @staticmethod
    def execute_export_job(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        job: ExportJob,
        *,
        runtime_status: RuntimeStatusRegistry | None = None,
    ) -> None:
        """Render, verify SHA-256, persist via StorageBackend & record completion/failure."""
        rt = runtime_status or get_default_runtime_status()
        if job.status != ExportJobStatus.PENDING:
            rt.record_export_duplicate_claim_skipped()
            logger.info(
                "Skipping export job %s because status is %s",
                job.id,
                job.status.value,
                extra={
                    "export_job_id": str(job.id),
                    "workspace_id": str(job.workspace_id),
                    "project_id": str(job.project_id),
                    "job_status": job.status.value,
                    "outcome": "skipped_non_pending",
                },
            )
            return

        started_at = datetime.now(UTC)
        claimed = ExportRepository.claim_pending_job(db, job.id, started_at=started_at)
        if not claimed:
            db.rollback()
            rt.record_export_duplicate_claim_skipped()
            logger.info(
                "Skipping export job %s because another worker already claimed it",
                job.id,
                extra={
                    "export_job_id": str(job.id),
                    "workspace_id": str(job.workspace_id),
                    "project_id": str(job.project_id),
                    "outcome": "skipped_duplicate_claim",
                },
            )
            return
        db.commit()
        db.refresh(job)

        start_perf = time.perf_counter()
        rt.record_export_started(str(job.id))
        logger.info(
            "Export job started",
            extra={
                "export_job_id": str(job.id),
                "workspace_id": str(job.workspace_id),
                "project_id": str(job.project_id),
                "export_format": job.export_format.value,
                "execution_mode": job.execution_mode,
            },
        )

        settings.CSV_TEMP_DIR.mkdir(parents=True, exist_ok=True)
        temp_file: Path | None = None
        storage_key: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=settings.CSV_TEMP_DIR,
                prefix=f"exp_{job.id}_",
                suffix=f".{job.export_format.value}",
                delete=False,
            ) as tmp:
                temp_file = Path(tmp.name)

            row_count, artifact_size, artifact_sha = ExportService._render_job_to_file(
                db, actor, settings, storage, job, temp_file
            )

            # Respect cancellation before committing final artifact
            db.refresh(job)
            if job.status == ExportJobStatus.CANCELLED:
                rt.record_export_completed(str(job.id))
                return

            storage_key = build_tenant_storage_key(
                str(job.workspace_id),
                str(job.project_id),
                "exports",
                str(job.id),
                job.output_filename,
            )
            with temp_file.open("rb") as fh:
                stored_meta = storage.save_stream(
                    storage_key,
                    fh,
                    content_type=job.content_type,
                    overwrite=True,
                )
            if stored_meta.sha256 != artifact_sha:
                raise AppError(
                    "Stored export artifact checksum did not match rendered output.",
                    code="EXPORT_SOURCE_CHECKSUM_MISMATCH",
                    status_code=500,
                )

            now = datetime.now(UTC)
            job.status = ExportJobStatus.COMPLETED
            job.progress = 100
            job.artifact_storage_key = storage_key
            job.artifact_size_bytes = artifact_size
            job.artifact_checksum_sha256 = artifact_sha
            job.row_count = row_count
            job.completed_at = now
            job.expires_at = now + timedelta(hours=settings.EXPORT_ARTIFACT_TTL_HOURS)
            done_evt = (
                ReportAuditEventType.DASHBOARD_EXPORT_COMPLETED
                if job.export_type == ExportSourceType.DASHBOARD
                else ReportAuditEventType.DATASET_EXPORT_COMPLETED
            )
            ExportRepository.create_audit_event(
                db,
                ReportAuditEvent(
                    id=uuid.uuid4(),
                    workspace_id=job.workspace_id,
                    project_id=job.project_id,
                    event_type=done_evt,
                    status="success",
                    actor_id=actor.user_id,
                    export_job_id=job.id,
                    dashboard_id=job.dashboard_id,
                    dataset_id=job.dataset_id,
                    dataset_version_id=job.dataset_version_id,
                    dashboard_revision_id=job.dashboard_revision_id,
                    details_json={
                        "artifact_size_bytes": artifact_size,
                        "artifact_checksum_sha256": artifact_sha,
                        "row_count": row_count,
                    },
                ),
            )
            db.commit()
            rt.record_export_completed(str(job.id))
            logger.info(
                "Export job completed",
                extra={
                    "export_job_id": str(job.id),
                    "workspace_id": str(job.workspace_id),
                    "project_id": str(job.project_id),
                    "row_count": row_count,
                    "artifact_size_bytes": artifact_size,
                    "duration_ms": round((time.perf_counter() - start_perf) * 1000, 2),
                    "outcome": "completed",
                },
            )
        except Exception as exc:
            db.rollback()
            if storage_key is not None:
                try:
                    storage.delete(storage_key)
                except Exception:
                    logger.warning(
                        "Failed deleting partial export artifact",
                        extra={"export_job_id": str(job.id)},
                    )
            err_code = exc.code if isinstance(exc, AppError) else "EXPORT_EXECUTION_FAILED"
            err_class = type(exc).__name__
            err_msg = (
                exc.message
                if isinstance(exc, AppError)
                else "Export execution failed unexpectedly."
            )
            rt.record_export_failed(str(job.id), error_code=err_code, error_class=err_class)
            fresh = ExportRepository.get_job_by_id(db, job.id)
            if fresh is not None and fresh.status != ExportJobStatus.CANCELLED:
                fresh.status = ExportJobStatus.FAILED
                fresh.error_code = err_code
                fresh.error_message = err_msg[:1000]
                fresh.completed_at = datetime.now(UTC)
                fail_evt = (
                    ReportAuditEventType.DASHBOARD_EXPORT_FAILED
                    if fresh.export_type == ExportSourceType.DASHBOARD
                    else ReportAuditEventType.DATASET_EXPORT_FAILED
                )
                ExportRepository.create_audit_event(
                    db,
                    ReportAuditEvent(
                        id=uuid.uuid4(),
                        workspace_id=fresh.workspace_id,
                        project_id=fresh.project_id,
                        event_type=fail_evt,
                        status="failed",
                        actor_id=actor.user_id,
                        export_job_id=fresh.id,
                        dashboard_id=fresh.dashboard_id,
                        dataset_id=fresh.dataset_id,
                        dataset_version_id=fresh.dataset_version_id,
                        details_json={"error_code": err_code},
                    ),
                )
                db.commit()
            logger.error(
                "Export job failed",
                extra={
                    "export_job_id": str(job.id),
                    "workspace_id": str(job.workspace_id),
                    "project_id": str(job.project_id),
                    "error_code": err_code,
                    "exception_class": err_class,
                    "duration_ms": round((time.perf_counter() - start_perf) * 1000, 2),
                    "outcome": "failed",
                },
            )
            if isinstance(exc, AppError):
                raise
            logger.exception("Export job %s failed", job.id)
            raise AppError(
                "Export execution failed.",
                code="EXPORT_EXECUTION_FAILED",
                status_code=500,
            ) from exc
        finally:
            if temp_file is not None and temp_file.exists():
                temp_file.unlink(missing_ok=True)

    @staticmethod
    def _render_job_to_file(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        job: ExportJob,
        output_path: Path,
    ) -> tuple[int, int, str]:
        if job.export_type == ExportSourceType.DASHBOARD:
            cfg = dict(job.request_config or {})
            req = DashboardExportRequest.model_validate(
                {k: v for k, v in cfg.items() if not k.startswith("_")}
            )
            pdf_secs, xlsx_sheets, meta_pairs, total_rows, warnings = _build_dashboard_render_data(
                db,
                actor,
                settings,
                storage,
                dashboard_id=job.dashboard_id,  # type: ignore[arg-type]
                workspace_id=job.workspace_id,
                project_id=job.project_id,
                dashboard_title=str(cfg.get("_pinned_title") or job.report_title or "Dashboard"),
                dashboard_description=cfg.get("_pinned_description"),
                snapshot_label=job.snapshot_mode or "published",
                revision_id=job.dashboard_revision_id,
                revision_number=cfg.get("_pinned_revision_number"),
                draft_version_number=job.draft_version_number,
                default_filters=list(cfg.get("_pinned_default_filters") or []),
                widgets_snapshot=list(cfg.get("_pinned_widgets") or []),
                export_format=job.export_format,
                widget_ids=req.widget_ids,
                dashboard_filter_overrides=req.dashboard_filters,
                runtime_filters=req.runtime_filters,
                include_descriptions=req.include_descriptions,
                strict_format_compatibility=req.strict_format_compatibility,
            )
            if job.export_format == ExportFormat.PDF:
                return render_pdf_report_file(
                    output_path,
                    title=str(job.report_title or cfg.get("_pinned_title") or "Dashboard Report"),
                    subtitle=cfg.get("_pinned_description") if req.include_descriptions else None,
                    metadata_rows=meta_pairs if req.include_metadata else None,
                    sections=pdf_secs,
                    orientation=req.orientation,
                    page_size=req.page_size,
                    max_pages=settings.EXPORT_MAX_PDF_PAGES,
                    max_table_rows=settings.EXPORT_MAX_PDF_ROWS,
                    max_bytes=settings.EXPORT_MAX_BYTES,
                )
            if job.export_format == ExportFormat.XLSX:
                return render_workbook_sections_to_xlsx_file(
                    output_path,
                    sheets=xlsx_sheets,
                    max_sheets=settings.EXPORT_MAX_XLSX_SHEETS,
                    max_rows_per_sheet=settings.EXPORT_MAX_XLSX_ROWS,
                    max_bytes=settings.EXPORT_MAX_BYTES,
                )
            csv_secs = [
                {
                    "title": s.get("title", "Section"),
                    "key_values": s.get("key_values"),
                    "headers": s.get("headers"),
                    "rows": s.get("rows"),
                }
                for s in xlsx_sheets
            ]
            if warnings:
                csv_secs.append(
                    {"title": "Warnings", "headers": ["Warning"], "rows": [[w] for w in warnings]}
                )
            return render_structured_sections_to_csv_file(
                output_path,
                title=str(job.report_title or "Dashboard Export"),
                sections=csv_secs,
                max_bytes=settings.EXPORT_MAX_BYTES,
            )

        # Dataset or Analytical export
        req = DatasetExportRequest.model_validate(job.request_config)
        assert job.dataset_id is not None and job.dataset_version_id is not None
        req_perm = (
            ProjectPermission.UPLOAD_DATASET
            if job.export_type == ExportSourceType.DATASET_RAW
            else ProjectPermission.EXPORT_REPORT
        )
        source = resolve_analytical_source(
            db,
            actor,
            storage,
            dataset_id=job.dataset_id,
            version_id=job.dataset_version_id,
            cleaning_run_id=job.cleaning_run_id,
            permission=req_perm,
        )
        _assert_source_checksums(storage, source)

        if job.export_type == ExportSourceType.DATASET_RAW:
            with output_path.open("wb") as out_f:
                total_bytes = 0
                for chunk in storage.open_stream(source.version.raw_storage_key):
                    total_bytes += len(chunk)
                    if total_bytes > settings.EXPORT_MAX_BYTES:
                        raise AppError(
                            "Raw file exceeds max export size "
                            f"({settings.EXPORT_MAX_BYTES} bytes).",
                            code="EXPORT_LIMIT_EXCEEDED",
                            status_code=422,
                        )
                    out_f.write(chunk)
            sha, size = compute_file_sha256_and_size(output_path)
            return int(source.version.row_count or 0), size, sha

        if job.export_type == ExportSourceType.DATASET_ANALYTICS:
            assert req.analytical_report is not None
            raw_res, secs, est_rows = build_analytical_report_sections(
                db,
                actor,
                settings,
                storage,
                source=source,
                spec=req.analytical_report,
                filters=req.filters,
            )
            meta_pairs = [
                ("Dataset", source.dataset.name),
                ("Version", source.version.version_number),
                ("Cleaning Run", str(source.cleaning_run.id) if source.cleaning_run else "None"),
                ("Report Type", req.analytical_report.report_type),
                ("Source Checksum", source.source_checksum_sha256),
            ]
            if job.export_format == ExportFormat.PDF:
                return render_pdf_report_file(
                    output_path,
                    title=str(job.report_title or f"{source.dataset.name} Analysis"),
                    subtitle=req.report_description,
                    metadata_rows=meta_pairs,
                    sections=secs,
                    orientation=req.pdf_options.orientation,
                    page_size=req.pdf_options.page_size,
                    max_pages=settings.EXPORT_MAX_PDF_PAGES,
                    max_table_rows=settings.EXPORT_MAX_PDF_ROWS,
                    max_bytes=settings.EXPORT_MAX_BYTES,
                )
            if job.export_format == ExportFormat.XLSX:
                sheets = [{"title": "Report Metadata", "key_values": meta_pairs}, *secs]
                return render_workbook_sections_to_xlsx_file(
                    output_path,
                    sheets=sheets,
                    max_sheets=settings.EXPORT_MAX_XLSX_SHEETS,
                    max_rows_per_sheet=settings.EXPORT_MAX_XLSX_ROWS,
                    max_bytes=settings.EXPORT_MAX_BYTES,
                )
            del raw_res, est_rows
            return render_structured_sections_to_csv_file(
                output_path,
                title=str(job.report_title or f"{source.dataset.name} Analysis"),
                sections=[{"title": "Report Metadata", "key_values": meta_pairs}, *secs],
                max_bytes=settings.EXPORT_MAX_BYTES,
            )

        # ExportSourceType.DATASET_ROWS
        with (
            materialized_storage_file(
                storage, source.storage_key, settings.CSV_TEMP_DIR
            ) as parquet_path,
            duckdb_connection(settings.CSV_TEMP_DIR) as conn,
        ):
            descriptors, by_name = inspect_parquet_descriptors(
                conn, parquet_path, source.schema_columns_raw
            )
            cols = list(req.selected_columns or [d.name for d in descriptors])
            validate_columns_exist(cols, by_name.keys())
            if req.sort_by:
                validate_columns_exist([req.sort_by], by_name.keys())
            where_sql, filter_params, _ = compile_filter_group(req.filters, by_name, settings)
            select_sql = ", ".join(quote_ident(c) for c in cols)
            sort_dir = "DESC" if req.sort_order == "desc" else "ASC"
            order_sql = f" ORDER BY {quote_ident(req.sort_by)} {sort_dir}" if req.sort_by else ""
            cap = _format_row_cap(job.export_format, "dataset_rows", settings)
            if req.limit is not None and req.limit > cap:
                raise AppError(
                    f"Requested export limit ({req.limit}) exceeds format cap of {cap}.",
                    code="EXPORT_LIMIT_EXCEEDED",
                    status_code=422,
                )
            query_limit = req.limit if req.limit is not None else (cap + 1)
            sql = (
                f"SELECT {select_sql} FROM read_parquet(?) WHERE {where_sql}"  # noqa: S608
                f"{order_sql} LIMIT ?"
            )
            params: list[Any] = [str(parquet_path), *filter_params, query_limit]

            if job.export_format == ExportFormat.CSV:
                return render_duckdb_query_to_csv_file(
                    conn,
                    sql,
                    params,
                    columns=cols,
                    output_path=output_path,
                    max_rows=cap,
                    max_bytes=settings.EXPORT_MAX_BYTES,
                    timeout_seconds=settings.EXPORT_EXECUTION_TIMEOUT_SECONDS,
                )
            if job.export_format == ExportFormat.XLSX:
                meta_pairs = [
                    ("Dataset", source.dataset.name),
                    ("Version Number", source.version.version_number),
                    (
                        "Cleaning Run ID",
                        str(source.cleaning_run.id) if source.cleaning_run else "None",
                    ),
                    ("Source Checksum", source.source_checksum_sha256),
                    ("Selected Columns", ", ".join(cols)),
                ]
                return render_duckdb_query_to_xlsx_file(
                    conn,
                    sql,
                    params,
                    columns=cols,
                    metadata_rows=meta_pairs,
                    output_path=output_path,
                    max_rows=cap,
                    max_bytes=settings.EXPORT_MAX_BYTES,
                    timeout_seconds=settings.EXPORT_EXECUTION_TIMEOUT_SECONDS,
                )

            # PDF for bounded tabular dataset rows
            raw_rows = execute_duckdb_fetchall(
                conn,
                sql,
                params,
                timeout_seconds=settings.EXPORT_EXECUTION_TIMEOUT_SECONDS,
            )
            if len(raw_rows) > cap:
                raise AppError(
                    f"PDF tabular dataset export is bounded to {cap} rows; use CSV or XLSX "
                    "for larger extracts.",
                    code="EXPORT_LIMIT_EXCEEDED",
                    status_code=422,
                )
            pdf_sec = [
                {
                    "title": f"Dataset Extract ({len(raw_rows)} rows)",
                    "headers": cols,
                    "rows": [list(r) for r in raw_rows],
                }
            ]
            meta_pairs = [
                ("Dataset", source.dataset.name),
                ("Version Number", source.version.version_number),
                ("Source Checksum", source.source_checksum_sha256),
                ("Row Count", len(raw_rows)),
            ]
            return render_pdf_report_file(
                output_path,
                title=str(job.report_title or source.dataset.name),
                subtitle=req.report_description,
                metadata_rows=meta_pairs,
                sections=pdf_sec,
                orientation=req.pdf_options.orientation,
                page_size=req.pdf_options.page_size,
                max_pages=settings.EXPORT_MAX_PDF_PAGES,
                max_table_rows=cap,
                max_bytes=settings.EXPORT_MAX_BYTES,
            )

    @staticmethod
    def _authorize_job_access(
        db: Session,
        actor: ActorIdentity,
        job: ExportJob,
    ) -> ProjectAccessContext:
        ctx = resolve_project_access(
            db,
            actor,
            job.project_id,
            expected_workspace_id=job.workspace_id,
            permission=ProjectPermission.EXPORT_REPORT,
        )
        if job.export_type == ExportSourceType.DATASET_RAW:
            resolve_project_access(
                db,
                actor,
                job.project_id,
                expected_workspace_id=job.workspace_id,
                permission=ProjectPermission.UPLOAD_DATASET,
            )
        if job.export_type == ExportSourceType.DASHBOARD and job.snapshot_mode == "draft":
            resolve_project_access(
                db,
                actor,
                job.project_id,
                expected_workspace_id=job.workspace_id,
                permission=ProjectPermission.CREATE_CUSTOMIZE_DASHBOARD,
            )
        return ctx

    @staticmethod
    def get_export_job(
        db: Session,
        actor: ActorIdentity,
        export_id: uuid.UUID,
    ) -> ExportJob:
        job = ExportRepository.get_job_by_id(db, export_id)
        if job is None:
            raise NotFoundError("Export job not found.")
        ExportService._authorize_job_access(db, actor, job)
        return job

    @staticmethod
    def list_project_exports(
        db: Session,
        actor: ActorIdentity,
        project_id: uuid.UUID,
        *,
        export_type: ExportSourceType | None = None,
        status_filter: ExportJobStatus | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[ExportJob], int]:
        ctx = resolve_project_access(
            db, actor, project_id, permission=ProjectPermission.EXPORT_REPORT
        )
        is_viewer = ctx.effective_project_role == ProjectRole.VIEWER
        return ExportRepository.list_jobs_in_project(
            db,
            workspace_id=ctx.workspace.id,
            project_id=ctx.project.id,
            export_type=export_type,
            status=status_filter,
            exclude_draft_dashboards=is_viewer,
            exclude_raw_datasets=is_viewer,
            limit=limit,
            offset=offset,
        )

    @staticmethod
    def prepare_export_download(
        db: Session,
        actor: ActorIdentity,
        storage: StorageBackend,
        export_id: uuid.UUID,
    ) -> tuple[ExportJob, Iterator[bytes]]:
        job = ExportRepository.get_job_by_id(db, export_id, for_update=True)
        if job is None:
            raise NotFoundError("Export job not found.")
        ExportService._authorize_job_access(db, actor, job)

        now = datetime.now(UTC)
        if job.status == ExportJobStatus.EXPIRED or (
            job.status == ExportJobStatus.COMPLETED
            and job.expires_at is not None
            and (
                job.expires_at.replace(tzinfo=UTC)
                if job.expires_at.tzinfo is None
                else job.expires_at
            )
            <= now
        ):
            if job.artifact_storage_key:
                storage.delete(job.artifact_storage_key)
                job.artifact_storage_key = None
            if job.status != ExportJobStatus.EXPIRED:
                job.status = ExportJobStatus.EXPIRED
                job.expired_at = now
                ExportRepository.create_audit_event(
                    db,
                    ReportAuditEvent(
                        id=uuid.uuid4(),
                        workspace_id=job.workspace_id,
                        project_id=job.project_id,
                        event_type=ReportAuditEventType.EXPORT_ARTIFACT_EXPIRED,
                        status="expired",
                        actor_id=actor.user_id,
                        export_job_id=job.id,
                        details_json={"reason": "ttl_expired_on_download"},
                    ),
                )
                db.commit()
            raise AppError(
                "Export artifact has expired and is no longer available for download.",
                code="EXPORT_ARTIFACT_EXPIRED",
                status_code=410,
            )

        if job.status != ExportJobStatus.COMPLETED or not job.artifact_storage_key:
            raise AppError(
                f"Export job is not ready for download (status={job.status.value}).",
                code="EXPORT_JOB_NOT_READY",
                status_code=409,
            )
        if not storage.exists(job.artifact_storage_key):
            raise AppError(
                "Export artifact is no longer present in storage.",
                code="EXPORT_SOURCE_UNAVAILABLE",
                status_code=404,
            )
        meta = storage.get_metadata(job.artifact_storage_key)
        if job.artifact_checksum_sha256 and meta.sha256 != job.artifact_checksum_sha256:
            raise AppError(
                "Stored export artifact failed checksum verification.",
                code="EXPORT_SOURCE_CHECKSUM_MISMATCH",
                status_code=409,
            )

        ExportRepository.create_audit_event(
            db,
            ReportAuditEvent(
                id=uuid.uuid4(),
                workspace_id=job.workspace_id,
                project_id=job.project_id,
                event_type=ReportAuditEventType.EXPORT_ARTIFACT_DOWNLOADED,
                status="success",
                actor_id=actor.user_id,
                export_job_id=job.id,
                dashboard_id=job.dashboard_id,
                dataset_id=job.dataset_id,
                dataset_version_id=job.dataset_version_id,
                details_json={"artifact_size_bytes": meta.size_bytes},
            ),
        )
        db.commit()
        return job, storage.open_stream(job.artifact_storage_key)

    @staticmethod
    def cancel_export_job(
        db: Session,
        actor: ActorIdentity,
        export_id: uuid.UUID,
    ) -> ExportJob:
        job = ExportRepository.get_job_by_id(db, export_id, for_update=True)
        if job is None:
            raise NotFoundError("Export job not found.")
        ctx = ExportService._authorize_job_access(db, actor, job)
        if (
            job.requested_by != actor.user_id
            and ctx.effective_project_role != ProjectRole.ADMIN
            and not ctx.is_workspace_owner
        ):
            raise ForbiddenError("Only the requester or project ADMIN may cancel an export job.")
        if job.status not in (ExportJobStatus.PENDING, ExportJobStatus.PROCESSING):
            raise ConflictError(f"Cannot cancel export job in terminal state '{job.status.value}'.")

        job.status = ExportJobStatus.CANCELLED
        job.cancelled_at = datetime.now(UTC)
        ExportRepository.create_audit_event(
            db,
            ReportAuditEvent(
                id=uuid.uuid4(),
                workspace_id=job.workspace_id,
                project_id=job.project_id,
                event_type=ReportAuditEventType.EXPORT_JOB_CANCELLED,
                status="cancelled",
                actor_id=actor.user_id,
                export_job_id=job.id,
                details_json={},
            ),
        )
        db.commit()
        db.refresh(job)
        return job

    @staticmethod
    def cleanup_expired_exports(
        db: Session,
        actor: ActorIdentity,
        storage: StorageBackend,
        project_id: uuid.UUID,
    ) -> dict[str, Any]:
        ctx = resolve_project_access(
            db, actor, project_id, permission=ProjectPermission.MANAGE_PROJECT_SETTINGS
        )
        now = datetime.now(UTC)
        expired_jobs = ExportRepository.list_expired_completed_jobs(
            db, project_id=ctx.project.id, now=now, limit=200
        )
        deleted_artifacts = 0
        for job in expired_jobs:
            if job.artifact_storage_key and storage.delete(job.artifact_storage_key):
                deleted_artifacts += 1
            job.artifact_storage_key = None
            job.status = ExportJobStatus.EXPIRED
            job.expired_at = now
            ExportRepository.create_audit_event(
                db,
                ReportAuditEvent(
                    id=uuid.uuid4(),
                    workspace_id=job.workspace_id,
                    project_id=job.project_id,
                    event_type=ReportAuditEventType.EXPORT_ARTIFACT_EXPIRED,
                    status="expired",
                    actor_id=actor.user_id,
                    export_job_id=job.id,
                    details_json={"reason": "retention_cleanup"},
                ),
            )
        db.commit()
        return {
            "project_id": ctx.project.id,
            "expired_jobs_count": len(expired_jobs),
            "deleted_artifacts_count": deleted_artifacts,
        }

    @staticmethod
    def list_audit_events(
        db: Session,
        actor: ActorIdentity,
        project_id: uuid.UUID,
        *,
        event_type: ReportAuditEventType | None = None,
        dashboard_id: uuid.UUID | None = None,
        dataset_id: uuid.UUID | None = None,
        export_job_id: uuid.UUID | None = None,
        share_id: uuid.UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[ReportAuditEvent], int]:
        ctx = resolve_project_access(
            db, actor, project_id, permission=ProjectPermission.MANAGE_PROJECT_SETTINGS
        )
        return ExportRepository.list_audit_events(
            db,
            workspace_id=ctx.workspace.id,
            project_id=ctx.project.id,
            event_type=event_type,
            dashboard_id=dashboard_id,
            dataset_id=dataset_id,
            export_job_id=export_job_id,
            share_id=share_id,
            limit=limit,
            offset=offset,
        )


def resolve_dashboard_for_export(
    db: Session,
    actor: ActorIdentity,
    dashboard_id: uuid.UUID,
) -> tuple[Dashboard, ProjectAccessContext]:
    dashboard = DashboardRepository.get_dashboard_by_id(db, dashboard_id, include_widgets=True)
    if dashboard is None:
        raise NotFoundError("Dashboard not found.")
    ctx = resolve_project_access(
        db,
        actor,
        dashboard.project_id,
        expected_workspace_id=dashboard.workspace_id,
        permission=ProjectPermission.EXPORT_REPORT,
    )
    resolve_project_access(
        db,
        actor,
        dashboard.project_id,
        expected_workspace_id=dashboard.workspace_id,
        permission=ProjectPermission.VIEW_PUBLISHED_DASHBOARD,
    )
    return dashboard, ctx


def execute_export_job_background(
    session_factory: sessionmaker[Session],
    storage: StorageBackend,
    settings: Settings,
    job_id: uuid.UUID,
    actor: ActorIdentity,
    runtime_status: RuntimeStatusRegistry | None = None,
) -> None:
    """Execute a queued export job cleanly inside an isolated background session."""
    start_perf = time.perf_counter()
    db = session_factory()
    try:
        job = ExportRepository.get_job_by_id(db, job_id)
        if job is None or job.status != ExportJobStatus.PENDING:
            logger.info(
                "Background export job skipped",
                extra={
                    "export_job_id": str(job_id),
                    "outcome": "missing" if job is None else f"skipped_{job.status.value.lower()}",
                },
            )
            return
        ExportService.execute_export_job(
            db, actor, settings, storage, job, runtime_status=runtime_status
        )
    except Exception as exc:
        if db.in_transaction():
            db.rollback()
        logger.warning(
            "Background export job terminated with failure",
            extra={
                "export_job_id": str(job_id),
                "exception_class": type(exc).__name__,
                "duration_ms": round((time.perf_counter() - start_perf) * 1000, 2),
                "outcome": "failed",
            },
        )
    finally:
        if db.in_transaction():
            db.rollback()
        db.close()
