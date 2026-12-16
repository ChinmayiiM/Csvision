"""Revocable, capability-based, published-revision-pinned dashboard sharing service."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import tempfile
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import (
    AppError,
    ConflictError,
    NotFoundError,
    StorageObjectNotFoundError,
    ValidationError,
)
from app.models.dashboard import Dashboard
from app.models.dashboard_revision import DashboardRevision
from app.models.dashboard_share import DashboardShare
from app.models.enums import (
    ChartType,
    DashboardShareStatus,
    DashboardStatus,
    ExportFormat,
    ReportAuditEventType,
    WidgetType,
)
from app.models.report_audit_event import ReportAuditEvent
from app.repositories.dashboard_repository import DashboardRepository
from app.repositories.dashboard_share_repository import DashboardShareRepository
from app.repositories.export_repository import ExportRepository
from app.schemas.analytics import FilterGroup
from app.schemas.dashboard_customization import DashboardThemeConfig
from app.schemas.dashboard_share import DashboardShareCreateRequest, PublicShareExportRequest
from app.services.dashboard_data_service import execute_widget_data
from app.services.export_csv_renderer import render_structured_sections_to_csv_file
from app.services.export_pdf_renderer import render_pdf_report_file
from app.services.export_safety import safe_download_filename
from app.services.export_service import _build_dashboard_render_data
from app.services.export_xlsx_renderer import render_workbook_sections_to_xlsx_file
from app.services.permission_service import ActorIdentity, ProjectPermission
from app.services.scoping_service import resolve_project_access
from app.services.share_rate_limiter import get_public_share_rate_limiter
from app.storage.base import StorageBackend

_PUBLIC_MAX_TABLE_ROWS = 25
_MIN_TOKEN_LEN = 24


def _hash_share_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("ascii")).hexdigest()


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt


def _parse_public_filters(
    filters_json: str | None,
    dashboard_filters_json: str | None,
) -> tuple[FilterGroup | None, dict[str, Any]]:
    runtime_fg: FilterGroup | None = None
    if filters_json:
        try:
            raw = json.loads(filters_json)
            runtime_fg = FilterGroup.model_validate(raw)
        except Exception as exc:
            raise ValidationError(
                "Invalid runtime 'filters' query parameter JSON.",
                details={"code": "INVALID_EXPORT_CONFIGURATION"},
            ) from exc

    dash_overrides: dict[str, Any] = {}
    if dashboard_filters_json:
        try:
            parsed = json.loads(dashboard_filters_json)
            if not isinstance(parsed, dict):
                raise ValueError("must be JSON object")
            dash_overrides = parsed
        except Exception as exc:
            raise ValidationError(
                "Invalid 'dashboard_filters' query parameter JSON.",
                details={"code": "INVALID_EXPORT_CONFIGURATION"},
            ) from exc
    return runtime_fg, dash_overrides


def _resolve_validated_share(
    db: Session,
    settings: Settings,
    *,
    raw_token: str,
    client_key: str,
) -> tuple[DashboardShare, Dashboard, DashboardRevision, datetime]:
    """Verify rate limit, token hash in constant time, status, expiry, limit & revision."""
    get_public_share_rate_limiter().check_and_record(
        f"share:{client_key}", limit_per_minute=settings.SHARE_PUBLIC_RATE_LIMIT_PER_MINUTE
    )

    if not raw_token or len(raw_token) < _MIN_TOKEN_LEN or len(raw_token) > 128:
        raise AppError(
            "Shared dashboard link was not found.",
            code="SHARE_NOT_FOUND",
            status_code=404,
        )
    try:
        computed_hash = _hash_share_token(raw_token)
    except UnicodeEncodeError as exc:
        raise AppError(
            "Shared dashboard link was not found.",
            code="SHARE_NOT_FOUND",
            status_code=404,
        ) from exc

    share = DashboardShareRepository.get_by_token_hash(db, computed_hash)
    if share is None or not hmac.compare_digest(share.token_hash, computed_hash):
        raise AppError(
            "Shared dashboard link was not found.",
            code="SHARE_NOT_FOUND",
            status_code=404,
        )

    now = datetime.now(UTC)

    def _audit_denial(ev_type: ReportAuditEventType, reason: str) -> None:
        ExportRepository.create_audit_event(
            db,
            ReportAuditEvent(
                id=uuid.uuid4(),
                workspace_id=share.workspace_id,
                project_id=share.project_id,
                event_type=ev_type,
                status="denied",
                actor_id=None,
                share_id=share.id,
                dashboard_id=share.dashboard_id,
                dashboard_revision_id=share.published_revision_id,
                details_json={"reason": reason},
            ),
        )
        db.commit()

    if share.status == DashboardShareStatus.REVOKED:
        _audit_denial(ReportAuditEventType.SHARE_ACCESS_DENIED, "revoked")
        raise AppError(
            "Shared dashboard link has been revoked.",
            code="SHARE_REVOKED",
            status_code=403,
        )

    exp = _as_utc(share.expires_at)
    if share.status == DashboardShareStatus.EXPIRED or (exp is not None and exp <= now):
        if share.status == DashboardShareStatus.ACTIVE:
            share.status = DashboardShareStatus.EXPIRED
        _audit_denial(ReportAuditEventType.SHARE_EXPIRED, "expired")
        raise AppError(
            "Shared dashboard link has expired.",
            code="SHARE_EXPIRED",
            status_code=403,
        )

    if share.max_accesses is not None and share.access_count >= share.max_accesses:
        _audit_denial(ReportAuditEventType.SHARE_ACCESS_DENIED, "access_limit_reached")
        raise AppError(
            "Shared dashboard link has reached its maximum access count.",
            code="SHARE_ACCESS_LIMIT_REACHED",
            status_code=403,
        )

    dashboard = DashboardRepository.get_dashboard_by_id(db, share.dashboard_id)
    rev = DashboardRepository.get_revision_by_id(
        db,
        workspace_id=share.workspace_id,
        project_id=share.project_id,
        dashboard_id=share.dashboard_id,
        revision_id=share.published_revision_id,
    )
    if (
        dashboard is None
        or dashboard.status != DashboardStatus.PUBLISHED
        or dashboard.published_revision_id is None
        or rev is None
        or not rev.is_published_snapshot
    ):
        _audit_denial(ReportAuditEventType.SHARE_ACCESS_DENIED, "revision_unavailable")
        raise AppError(
            "Shared dashboard revision is unavailable (unpublished or archived).",
            code="SHARE_REVISION_UNAVAILABLE",
            status_code=403,
        )

    return share, dashboard, rev, now


class DashboardShareService:
    """Manage revocable, revision-pinned dashboard share capabilities and public reads."""

    @staticmethod
    def create_share(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        dashboard_id: uuid.UUID,
        request: DashboardShareCreateRequest,
    ) -> dict[str, Any]:
        dashboard = DashboardRepository.get_dashboard_by_id(db, dashboard_id)
        if dashboard is None:
            raise NotFoundError("Dashboard not found.")
        resolve_project_access(
            db,
            actor,
            dashboard.project_id,
            expected_workspace_id=dashboard.workspace_id,
            permission=ProjectPermission.PUBLISH_DASHBOARD,
        )
        if dashboard.status != DashboardStatus.PUBLISHED or dashboard.published_revision_id is None:
            raise AppError(
                "Share links can only be created for currently PUBLISHED dashboards with a "
                "published revision snapshot.",
                code="SHARE_REVISION_UNAVAILABLE",
                status_code=409,
            )

        rev = DashboardRepository.get_revision_by_id(
            db,
            workspace_id=dashboard.workspace_id,
            project_id=dashboard.project_id,
            dashboard_id=dashboard.id,
            revision_id=dashboard.published_revision_id,
        )
        if rev is None or not rev.is_published_snapshot:
            raise AppError(
                "Published dashboard snapshot could not be verified.",
                code="SHARE_REVISION_UNAVAILABLE",
                status_code=409,
            )

        now = datetime.now(UTC)
        max_days = settings.SHARE_MAX_EXPIRY_DAYS
        if request.expires_at is not None:
            exp = _as_utc(request.expires_at)
            assert exp is not None
            if exp <= now:
                raise ValidationError("Share expiration timestamp must be in the future.")
            if exp > now + timedelta(days=max_days):
                raise ValidationError(
                    f"Share expiration cannot exceed {max_days} days from creation."
                )
        elif request.expires_in_hours is not None:
            if request.expires_in_hours > max_days * 24:
                raise ValidationError(
                    f"Share expires_in_hours cannot exceed {max_days * 24} hours."
                )
            exp = now + timedelta(hours=request.expires_in_hours)
        else:
            exp = None

        if (
            request.max_accesses is not None
            and request.max_accesses > settings.SHARE_MAX_ACCESS_COUNT_CAP
        ):
            raise ValidationError(
                f"Share max_accesses cannot exceed {settings.SHARE_MAX_ACCESS_COUNT_CAP}."
            )

        raw_token = secrets.token_urlsafe(32)
        token_hash = _hash_share_token(raw_token)

        share = DashboardShare(
            id=uuid.uuid4(),
            workspace_id=dashboard.workspace_id,
            project_id=dashboard.project_id,
            dashboard_id=dashboard.id,
            published_revision_id=rev.id,
            token_hash=token_hash,
            status=DashboardShareStatus.ACTIVE,
            label=request.label.strip() if request.label else None,
            allow_exports=request.allow_exports,
            max_accesses=request.max_accesses,
            access_count=0,
            expires_at=exp,
            created_by=actor.user_id,
            metadata_json={"published_revision_number": rev.revision_number},
        )
        DashboardShareRepository.create_share(db, share)
        ExportRepository.create_audit_event(
            db,
            ReportAuditEvent(
                id=uuid.uuid4(),
                workspace_id=dashboard.workspace_id,
                project_id=dashboard.project_id,
                event_type=ReportAuditEventType.SHARE_CREATED,
                status="success",
                actor_id=actor.user_id,
                share_id=share.id,
                dashboard_id=dashboard.id,
                dashboard_revision_id=rev.id,
                details_json={
                    "allow_exports": share.allow_exports,
                    "max_accesses": share.max_accesses,
                    "expires_at": exp.isoformat() if exp else None,
                },
            ),
        )
        db.commit()
        db.refresh(share)
        return {
            "id": share.id,
            "workspace_id": share.workspace_id,
            "project_id": share.project_id,
            "dashboard_id": share.dashboard_id,
            "published_revision_id": share.published_revision_id,
            "status": share.status,
            "label": share.label,
            "allow_exports": share.allow_exports,
            "max_accesses": share.max_accesses,
            "access_count": share.access_count,
            "last_accessed_at": share.last_accessed_at,
            "expires_at": share.expires_at,
            "revoked_at": share.revoked_at,
            "revoked_by": share.revoked_by,
            "created_by": share.created_by,
            "created_at": share.created_at,
            "updated_at": share.updated_at,
            "share_token": raw_token,
            "public_path": f"{settings.API_V1_PREFIX}/shared/dashboards/{raw_token}",
        }

    @staticmethod
    def list_shares(
        db: Session,
        actor: ActorIdentity,
        dashboard_id: uuid.UUID,
        *,
        status_filter: DashboardShareStatus | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[DashboardShare], int]:
        dashboard = DashboardRepository.get_dashboard_by_id(db, dashboard_id)
        if dashboard is None:
            raise NotFoundError("Dashboard not found.")
        resolve_project_access(
            db,
            actor,
            dashboard.project_id,
            expected_workspace_id=dashboard.workspace_id,
            permission=ProjectPermission.PUBLISH_DASHBOARD,
        )
        return DashboardShareRepository.list_for_dashboard(
            db,
            workspace_id=dashboard.workspace_id,
            project_id=dashboard.project_id,
            dashboard_id=dashboard.id,
            status=status_filter,
            limit=limit,
            offset=offset,
        )

    @staticmethod
    def get_share(
        db: Session,
        actor: ActorIdentity,
        dashboard_id: uuid.UUID,
        share_id: uuid.UUID,
    ) -> DashboardShare:
        dashboard = DashboardRepository.get_dashboard_by_id(db, dashboard_id)
        if dashboard is None:
            raise NotFoundError("Dashboard not found.")
        resolve_project_access(
            db,
            actor,
            dashboard.project_id,
            expected_workspace_id=dashboard.workspace_id,
            permission=ProjectPermission.PUBLISH_DASHBOARD,
        )
        share = DashboardShareRepository.get_by_id_in_dashboard(
            db,
            workspace_id=dashboard.workspace_id,
            project_id=dashboard.project_id,
            dashboard_id=dashboard.id,
            share_id=share_id,
        )
        if share is None:
            raise NotFoundError("Dashboard share link not found.")
        return share

    @staticmethod
    def revoke_share(
        db: Session,
        actor: ActorIdentity,
        dashboard_id: uuid.UUID,
        share_id: uuid.UUID,
    ) -> DashboardShare:
        dashboard = DashboardRepository.get_dashboard_by_id(db, dashboard_id)
        if dashboard is None:
            raise NotFoundError("Dashboard not found.")
        resolve_project_access(
            db,
            actor,
            dashboard.project_id,
            expected_workspace_id=dashboard.workspace_id,
            permission=ProjectPermission.PUBLISH_DASHBOARD,
        )
        share = DashboardShareRepository.get_by_id_in_dashboard(
            db,
            workspace_id=dashboard.workspace_id,
            project_id=dashboard.project_id,
            dashboard_id=dashboard.id,
            share_id=share_id,
            for_update=True,
        )
        if share is None:
            raise NotFoundError("Dashboard share link not found.")
        if share.status == DashboardShareStatus.REVOKED:
            raise ConflictError("Dashboard share link is already revoked.")

        now = datetime.now(UTC)
        share.status = DashboardShareStatus.REVOKED
        share.revoked_at = now
        share.revoked_by = actor.user_id
        ExportRepository.create_audit_event(
            db,
            ReportAuditEvent(
                id=uuid.uuid4(),
                workspace_id=share.workspace_id,
                project_id=share.project_id,
                event_type=ReportAuditEventType.SHARE_REVOKED,
                status="success",
                actor_id=actor.user_id,
                share_id=share.id,
                dashboard_id=share.dashboard_id,
                dashboard_revision_id=share.published_revision_id,
                details_json={},
            ),
        )
        db.commit()
        db.refresh(share)
        return share

    @staticmethod
    def get_public_shared_dashboard(
        db: Session,
        settings: Settings,
        storage: StorageBackend,
        *,
        raw_token: str,
        client_key: str,
        filters_json: str | None = None,
        dashboard_filters_json: str | None = None,
    ) -> dict[str, Any]:
        share, dashboard, rev, now = _resolve_validated_share(
            db, settings, raw_token=raw_token, client_key=client_key
        )
        runtime_fg, dash_overrides = _parse_public_filters(filters_json, dashboard_filters_json)

        from app.services.dashboard_service import _enrich_widget_dict

        grid_cols = int((rev.layout_config or {}).get("columns", 12))
        ordered_snaps = sorted(
            [w for w in (rev.widgets_snapshot or []) if bool(w.get("is_visible", True))],
            key=lambda w: int(w.get("display_order", 0)),
        )
        widgets_out: list[dict[str, Any]] = []
        overall_warnings: list[str] = []

        for w in ordered_snaps:
            enriched = _enrich_widget_dict(
                w, desktop_columns=grid_cols, layout_config=rev.layout_config
            )
            w_type = WidgetType(w["widget_type"])
            c_type = ChartType(w["chart_type"]) if w.get("chart_type") else None
            ds_id = uuid.UUID(str(w["dataset_id"])) if w.get("dataset_id") else None
            ver_id = (
                uuid.UUID(str(w["dataset_version_id"])) if w.get("dataset_version_id") else None
            )
            cr_id = uuid.UUID(str(w["cleaning_run_id"])) if w.get("cleaning_run_id") else None

            try:
                w_data = execute_widget_data(
                    db,
                    None,
                    settings,
                    storage,
                    dashboard_id=dashboard.id,
                    widget_id=uuid.UUID(str(w["id"])),
                    project_id=share.project_id,
                    workspace_id=share.workspace_id,
                    title=str(w["title"]),
                    widget_type=w_type,
                    chart_type=c_type,
                    dataset_id=ds_id,
                    dataset_version_id=ver_id,
                    cleaning_run_id=cr_id,
                    expected_source_checksum=w.get("expected_source_checksum"),
                    configuration=dict(w.get("configuration") or {}),
                    data_source_config=dict(w.get("data_source_config") or {}),
                    dashboard_default_filters=list(rev.default_filters or []),
                    dashboard_filter_overrides=dash_overrides,
                    runtime_filters=runtime_fg,
                    page=1,
                    page_size=_PUBLIC_MAX_TABLE_ROWS,
                    use_cache=True,
                    verified_share_scope=(share.workspace_id, share.project_id),
                )
            except (ConflictError, NotFoundError, StorageObjectNotFoundError) as exc:
                msg = (
                    exc.message
                    if hasattr(exc, "message")
                    else "Underlying data source is unavailable."
                )
                code = (
                    (exc.details or {}).get("code")
                    if hasattr(exc, "details") and isinstance(exc.details, dict)
                    else None
                )
                if code == "SHARE_REVISION_UNAVAILABLE":
                    ExportRepository.create_audit_event(
                        db,
                        ReportAuditEvent(
                            id=uuid.uuid4(),
                            workspace_id=share.workspace_id,
                            project_id=share.project_id,
                            event_type=ReportAuditEventType.SHARE_ACCESS_DENIED,
                            status="denied",
                            actor_id=None,
                            share_id=share.id,
                            dashboard_id=share.dashboard_id,
                            dashboard_revision_id=rev.id,
                            details_json={"reason": "archived_source_dataset"},
                        ),
                    )
                    db.commit()
                    raise AppError(
                        msg,
                        code="SHARE_REVISION_UNAVAILABLE",
                        status_code=403,
                    ) from exc

                widgets_out.append(
                    {
                        "widget_id": uuid.UUID(str(w["id"])),
                        "title": str(w["title"]),
                        "description": w.get("description"),
                        "widget_type": w_type.value,
                        "chart_type": c_type.value if c_type else None,
                        "position_x": int(w["position_x"]),
                        "position_y": int(w["position_y"]),
                        "width": int(w["width"]),
                        "height": int(w["height"]),
                        "display_order": int(w["display_order"]),
                        "responsive_layout": enriched.get("responsive_layout") or {},
                        "display_options": dict(w.get("display_options") or {}),
                        "error": msg,
                    }
                )
                continue

            overall_warnings.extend(w_data.get("warnings") or [])
            widgets_out.append(
                {
                    "widget_id": uuid.UUID(str(w["id"])),
                    "title": str(w["title"]),
                    "description": w.get("description"),
                    "widget_type": w_type.value,
                    "chart_type": c_type.value if c_type else None,
                    "position_x": int(w["position_x"]),
                    "position_y": int(w["position_y"]),
                    "width": int(w["width"]),
                    "height": int(w["height"]),
                    "display_order": int(w["display_order"]),
                    "responsive_layout": enriched.get("responsive_layout") or {},
                    "display_options": dict(w.get("display_options") or {}),
                    "data_schema": w_data.get("data_schema") or {},
                    "labels": w_data.get("labels") or [],
                    "series": w_data.get("series") or [],
                    "values": w_data.get("values") or [],
                    "rows": w_data.get("rows") or [],
                    "metadata": w_data.get("metadata") or {},
                    "warnings": w_data.get("warnings") or [],
                }
            )

        updated = DashboardShareRepository.increment_access_count_if_allowed(
            db, share_id=share.id, now=now
        )
        if updated != 1:
            db.rollback()
            raise AppError(
                "Shared dashboard link has reached its maximum access count or expired.",
                code="SHARE_ACCESS_LIMIT_REACHED",
                status_code=403,
            )

        ExportRepository.create_audit_event(
            db,
            ReportAuditEvent(
                id=uuid.uuid4(),
                workspace_id=share.workspace_id,
                project_id=share.project_id,
                event_type=ReportAuditEventType.SHARE_ACCESSED,
                status="success",
                actor_id=None,
                share_id=share.id,
                dashboard_id=dashboard.id,
                dashboard_revision_id=rev.id,
                details_json={"widget_count": len(widgets_out)},
            ),
        )
        db.commit()

        sanitized_theme = DashboardThemeConfig.model_validate(rev.theme_config or {}).model_dump(
            mode="json"
        )
        # Strip dataset_id from public default_filters metadata
        safe_filters = [
            {k: v for k, v in f.items() if k != "mappings"}
            for f in (rev.default_filters or [])
            if isinstance(f, dict)
        ]

        return {
            "share_label": share.label,
            "dashboard_name": rev.dashboard_name or dashboard.name,
            "dashboard_description": (
                rev.dashboard_description if rev.dashboard_name is not None else None
            ),
            "published_revision_number": rev.revision_number,
            "published_at": rev.published_at or dashboard.published_at,
            "expires_at": share.expires_at,
            "allow_exports": share.allow_exports,
            "layout_config": dict(rev.layout_config or {}),
            "theme_config": sanitized_theme,
            "default_filters": safe_filters,
            "widgets": widgets_out,
            "warnings": list(dict.fromkeys(overall_warnings)),
        }

    @staticmethod
    def export_public_shared_dashboard(
        db: Session,
        settings: Settings,
        storage: StorageBackend,
        *,
        raw_token: str,
        client_key: str,
        request: PublicShareExportRequest,
    ) -> tuple[bytes, str, str]:
        share, dashboard, rev, now = _resolve_validated_share(
            db, settings, raw_token=raw_token, client_key=client_key
        )
        if not share.allow_exports:
            ExportRepository.create_audit_event(
                db,
                ReportAuditEvent(
                    id=uuid.uuid4(),
                    workspace_id=share.workspace_id,
                    project_id=share.project_id,
                    event_type=ReportAuditEventType.SHARE_ACCESS_DENIED,
                    status="denied",
                    actor_id=None,
                    share_id=share.id,
                    dashboard_id=share.dashboard_id,
                    dashboard_revision_id=rev.id,
                    details_json={"reason": "exports_disabled_for_share"},
                ),
            )
            db.commit()
            raise AppError(
                "Exports are not permitted by this dashboard share link.",
                code="EXPORT_ACCESS_DENIED",
                status_code=403,
            )

        dash_title = rev.dashboard_name or dashboard.name
        dash_desc = rev.dashboard_description if rev.dashboard_name is not None else None

        try:
            pdf_secs, xlsx_sheets, meta_pairs, _, warnings = _build_dashboard_render_data(
                db,
                None,
                settings,
                storage,
                dashboard_id=dashboard.id,
                workspace_id=share.workspace_id,
                project_id=share.project_id,
                dashboard_title=dash_title,
                dashboard_description=dash_desc,
                snapshot_label="published_shared",
                revision_id=rev.id,
                revision_number=rev.revision_number,
                draft_version_number=None,
                default_filters=list(rev.default_filters or []),
                widgets_snapshot=list(rev.widgets_snapshot or []),
                export_format=request.export_format,
                widget_ids=request.widget_ids,
                dashboard_filter_overrides=request.dashboard_filters,
                runtime_filters=request.runtime_filters,
                include_descriptions=request.include_descriptions,
                strict_format_compatibility=False,
                verified_share_scope=(share.workspace_id, share.project_id),
            )
        except AppError as exc:
            if "archived" in exc.message.lower():
                raise AppError(
                    exc.message,
                    code="SHARE_REVISION_UNAVAILABLE",
                    status_code=403,
                ) from exc
            raise

        updated = DashboardShareRepository.increment_access_count_if_allowed(
            db, share_id=share.id, now=now
        )
        if updated != 1:
            db.rollback()
            raise AppError(
                "Shared dashboard link has reached its maximum access count or expired.",
                code="SHARE_ACCESS_LIMIT_REACHED",
                status_code=403,
            )

        settings.CSV_TEMP_DIR.mkdir(parents=True, exist_ok=True)
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=settings.CSV_TEMP_DIR,
                prefix=f"share_exp_{share.id}_",
                suffix=f".{request.export_format.value}",
                delete=False,
            ) as tmp:
                tmp_path = Path(tmp.name)

            if request.export_format == ExportFormat.PDF:
                render_pdf_report_file(
                    tmp_path,
                    title=dash_title,
                    subtitle=dash_desc if request.include_descriptions else None,
                    metadata_rows=meta_pairs,
                    sections=pdf_secs,
                    orientation=request.orientation,
                    page_size=request.page_size,
                    max_pages=settings.EXPORT_MAX_PDF_PAGES,
                    max_table_rows=settings.EXPORT_MAX_PDF_ROWS,
                    max_bytes=settings.EXPORT_MAX_BYTES,
                )
                ctype = "application/pdf"
            elif request.export_format == ExportFormat.XLSX:
                render_workbook_sections_to_xlsx_file(
                    tmp_path,
                    sheets=xlsx_sheets,
                    max_sheets=settings.EXPORT_MAX_XLSX_SHEETS,
                    max_rows_per_sheet=settings.EXPORT_MAX_XLSX_ROWS,
                    max_bytes=settings.EXPORT_MAX_BYTES,
                )
                ctype = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            else:
                render_structured_sections_to_csv_file(
                    tmp_path,
                    title=dash_title,
                    sections=[
                        {
                            "title": s.get("title", "Section"),
                            "key_values": s.get("key_values"),
                            "headers": s.get("headers"),
                            "rows": s.get("rows"),
                        }
                        for s in xlsx_sheets
                    ],
                    max_bytes=settings.EXPORT_MAX_BYTES,
                )
                ctype = "text/csv; charset=utf-8"

            data_bytes = tmp_path.read_bytes()
        finally:
            if tmp_path is not None and tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

        ExportRepository.create_audit_event(
            db,
            ReportAuditEvent(
                id=uuid.uuid4(),
                workspace_id=share.workspace_id,
                project_id=share.project_id,
                event_type=ReportAuditEventType.SHARE_ACCESSED,
                status="success",
                actor_id=None,
                share_id=share.id,
                dashboard_id=dashboard.id,
                dashboard_revision_id=rev.id,
                details_json={"exported": True, "format": request.export_format.value},
            ),
        )
        db.commit()
        fname = safe_download_filename(dash_title, "shared_dashboard", request.export_format.value)
        del warnings
        return data_bytes, ctype, fname
