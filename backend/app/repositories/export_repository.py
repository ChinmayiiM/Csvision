"""Repository for tenant-scoped ExportJob and append-only ReportAuditEvent persistence."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import Session

from app.models.enums import (
    ExportJobStatus,
    ExportSourceType,
    ReportAuditEventType,
)
from app.models.export_job import ExportJob
from app.models.report_audit_event import ReportAuditEvent


class ExportRepository:
    """Data-access layer for export jobs and reporting audit events."""

    @staticmethod
    def get_job_by_id(
        db: Session,
        export_id: uuid.UUID,
        *,
        for_update: bool = False,
    ) -> ExportJob | None:
        stmt = select(ExportJob).where(ExportJob.id == export_id)
        if for_update:
            stmt = stmt.with_for_update()
        return db.scalar(stmt)

    @staticmethod
    def get_idempotent_job(
        db: Session,
        *,
        project_id: uuid.UUID,
        requested_by: uuid.UUID,
        idempotency_key: str,
    ) -> ExportJob | None:
        stmt = select(ExportJob).where(
            ExportJob.project_id == project_id,
            ExportJob.requested_by == requested_by,
            ExportJob.idempotency_key == idempotency_key,
            ExportJob.status.in_(
                (
                    ExportJobStatus.PENDING,
                    ExportJobStatus.PROCESSING,
                    ExportJobStatus.COMPLETED,
                )
            ),
        )
        return db.scalar(stmt)

    @staticmethod
    def count_active_jobs_in_project(db: Session, project_id: uuid.UUID) -> int:
        stmt = select(func.count()).where(
            ExportJob.project_id == project_id,
            ExportJob.status.in_((ExportJobStatus.PENDING, ExportJobStatus.PROCESSING)),
        )
        return int(db.scalar(stmt) or 0)

    @staticmethod
    def list_jobs_in_project(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        export_type: ExportSourceType | None = None,
        status: ExportJobStatus | None = None,
        exclude_draft_dashboards: bool = False,
        exclude_raw_datasets: bool = False,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[ExportJob], int]:
        stmt = select(ExportJob).where(
            ExportJob.workspace_id == workspace_id,
            ExportJob.project_id == project_id,
        )
        if export_type is not None:
            stmt = stmt.where(ExportJob.export_type == export_type)
        if status is not None:
            stmt = stmt.where(ExportJob.status == status)
        if exclude_draft_dashboards:
            stmt = stmt.where(
                (ExportJob.snapshot_mode.is_(None)) | (ExportJob.snapshot_mode != "draft")
            )
        if exclude_raw_datasets:
            stmt = stmt.where(ExportJob.export_type != ExportSourceType.DATASET_RAW)

        total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
        items = list(
            db.scalars(stmt.order_by(ExportJob.created_at.desc()).limit(limit).offset(offset)).all()
        )
        return items, total

    @staticmethod
    def list_expired_completed_jobs(
        db: Session,
        *,
        project_id: uuid.UUID,
        now: datetime,
        limit: int = 100,
    ) -> list[ExportJob]:
        stmt = (
            select(ExportJob)
            .where(
                ExportJob.project_id == project_id,
                ExportJob.status == ExportJobStatus.COMPLETED,
                ExportJob.expires_at.is_not(None),
                ExportJob.expires_at <= now,
            )
            .limit(limit)
        )
        return list(db.scalars(stmt).all())

    @staticmethod
    def claim_pending_job(
        db: Session,
        export_id: uuid.UUID,
        *,
        started_at: datetime,
    ) -> bool:
        """Atomically transition a PENDING export job to PROCESSING (compare-and-swap)."""
        result = db.execute(
            update(ExportJob)
            .where(
                ExportJob.id == export_id,
                ExportJob.status == ExportJobStatus.PENDING,
            )
            .values(
                status=ExportJobStatus.PROCESSING,
                started_at=started_at,
                progress=15,
                updated_at=started_at,
            )
        )
        return (result.rowcount or 0) == 1

    @staticmethod
    def list_stale_jobs(
        db: Session,
        *,
        cutoff: datetime,
        limit: int = 100,
    ) -> list[ExportJob]:
        """Find PENDING or PROCESSING export jobs orphaned past the stale threshold."""
        stmt = (
            select(ExportJob)
            .where(
                or_(
                    and_(
                        ExportJob.status == ExportJobStatus.PROCESSING,
                        or_(
                            ExportJob.started_at.is_(None),
                            ExportJob.started_at <= cutoff,
                        ),
                    ),
                    and_(
                        ExportJob.status == ExportJobStatus.PENDING,
                        ExportJob.created_at <= cutoff,
                    ),
                )
            )
            .order_by(ExportJob.created_at.asc())
            .limit(limit)
        )
        return list(db.scalars(stmt).all())

    @staticmethod
    def get_job_status_counts(db: Session, *, stale_cutoff: datetime) -> dict[str, int]:
        """Return bounded non-sensitive aggregate export job counts across statuses."""
        rows = db.execute(select(ExportJob.status, func.count()).group_by(ExportJob.status)).all()
        counts = {status.value.lower(): 0 for status in ExportJobStatus}
        for job_status, cnt in rows:
            key = (
                job_status.value.lower()
                if isinstance(job_status, ExportJobStatus)
                else str(job_status).lower()
            )
            counts[key] = int(cnt or 0)
        stale_count = int(
            db.scalar(
                select(func.count()).where(
                    or_(
                        and_(
                            ExportJob.status == ExportJobStatus.PROCESSING,
                            or_(
                                ExportJob.started_at.is_(None),
                                ExportJob.started_at <= stale_cutoff,
                            ),
                        ),
                        and_(
                            ExportJob.status == ExportJobStatus.PENDING,
                            ExportJob.created_at <= stale_cutoff,
                        ),
                    )
                )
            )
            or 0
        )
        counts["stale"] = stale_count
        return counts

    @staticmethod
    def create_job(db: Session, job: ExportJob) -> ExportJob:
        db.add(job)
        db.flush()
        return job

    @staticmethod
    def create_audit_event(db: Session, event: ReportAuditEvent) -> ReportAuditEvent:
        db.add(event)
        db.flush()
        return event

    @staticmethod
    def list_audit_events(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        event_type: ReportAuditEventType | None = None,
        dashboard_id: uuid.UUID | None = None,
        dataset_id: uuid.UUID | None = None,
        export_job_id: uuid.UUID | None = None,
        share_id: uuid.UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[ReportAuditEvent], int]:
        stmt = select(ReportAuditEvent).where(
            ReportAuditEvent.workspace_id == workspace_id,
            ReportAuditEvent.project_id == project_id,
        )
        if event_type is not None:
            stmt = stmt.where(ReportAuditEvent.event_type == event_type)
        if dashboard_id is not None:
            stmt = stmt.where(ReportAuditEvent.dashboard_id == dashboard_id)
        if dataset_id is not None:
            stmt = stmt.where(ReportAuditEvent.dataset_id == dataset_id)
        if export_job_id is not None:
            stmt = stmt.where(ReportAuditEvent.export_job_id == export_job_id)
        if share_id is not None:
            stmt = stmt.where(ReportAuditEvent.share_id == share_id)

        total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
        items = list(
            db.scalars(
                stmt.order_by(ReportAuditEvent.created_at.desc()).limit(limit).offset(offset)
            ).all()
        )
        return items, total
