"""Repository for Phase 8 dataset lifecycle audit events and batched dependency queries."""

from __future__ import annotations

import uuid

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.models.dashboard import Dashboard
from app.models.dashboard_revision import DashboardRevision
from app.models.dashboard_widget import DashboardWidget
from app.models.dataset_analysis import DatasetAnalysis
from app.models.dataset_cleaning_run import DatasetCleaningRun
from app.models.dataset_lifecycle_event import DatasetLifecycleEvent
from app.models.dataset_profile import DatasetProfile
from app.models.enums import LifecycleEventType
from app.models.export_job import ExportJob
from app.models.report_audit_event import ReportAuditEvent


class DatasetLifecycleRepository:
    """Tenant-scoped queries for lifecycle events, lineage, and dependency discovery."""

    @staticmethod
    def create_event(db: Session, event: DatasetLifecycleEvent) -> DatasetLifecycleEvent:
        db.add(event)
        db.flush()
        return event

    @staticmethod
    def list_events(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_id: uuid.UUID,
        event_type: LifecycleEventType | None = None,
        version_id: uuid.UUID | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[DatasetLifecycleEvent], int]:
        base_stmt = select(DatasetLifecycleEvent).where(
            DatasetLifecycleEvent.workspace_id == workspace_id,
            DatasetLifecycleEvent.project_id == project_id,
            DatasetLifecycleEvent.dataset_id == dataset_id,
        )
        if event_type is not None:
            base_stmt = base_stmt.where(DatasetLifecycleEvent.event_type == event_type)
        if version_id is not None:
            base_stmt = base_stmt.where(DatasetLifecycleEvent.version_id == version_id)

        total = int(db.scalar(select(func.count()).select_from(base_stmt.subquery())) or 0)
        items_stmt = (
            base_stmt.order_by(desc(DatasetLifecycleEvent.created_at)).limit(limit).offset(offset)
        )
        return list(db.scalars(items_stmt).all()), total

    @staticmethod
    def get_latest_activation_event(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_id: uuid.UUID,
    ) -> DatasetLifecycleEvent | None:
        stmt = (
            select(DatasetLifecycleEvent)
            .where(
                DatasetLifecycleEvent.workspace_id == workspace_id,
                DatasetLifecycleEvent.project_id == project_id,
                DatasetLifecycleEvent.dataset_id == dataset_id,
                DatasetLifecycleEvent.event_type.in_(
                    [
                        LifecycleEventType.VERSION_PROMOTED,
                        LifecycleEventType.VERSION_ROLLED_BACK,
                    ]
                ),
            )
            .order_by(desc(DatasetLifecycleEvent.created_at))
            .limit(1)
        )
        return db.scalar(stmt)

    @staticmethod
    def count_events_for_dataset(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_id: uuid.UUID,
    ) -> int:
        stmt = select(func.count(DatasetLifecycleEvent.id)).where(
            DatasetLifecycleEvent.workspace_id == workspace_id,
            DatasetLifecycleEvent.project_id == project_id,
            DatasetLifecycleEvent.dataset_id == dataset_id,
        )
        return int(db.scalar(stmt) or 0)

    @staticmethod
    def count_export_jobs_for_dataset(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID | None = None,
    ) -> int:
        stmt = select(func.count(ExportJob.id)).where(
            ExportJob.workspace_id == workspace_id,
            ExportJob.project_id == project_id,
            ExportJob.dataset_id == dataset_id,
        )
        if version_id is not None:
            stmt = stmt.where(ExportJob.dataset_version_id == version_id)
        return int(db.scalar(stmt) or 0)

    @staticmethod
    def count_report_audit_events_for_dataset(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID | None = None,
    ) -> int:
        stmt = select(func.count(ReportAuditEvent.id)).where(
            ReportAuditEvent.workspace_id == workspace_id,
            ReportAuditEvent.project_id == project_id,
            ReportAuditEvent.dataset_id == dataset_id,
        )
        if version_id is not None:
            stmt = stmt.where(ReportAuditEvent.dataset_version_id == version_id)
        return int(db.scalar(stmt) or 0)

    @staticmethod
    def list_profiles_for_versions(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        version_ids: list[uuid.UUID],
    ) -> dict[uuid.UUID, DatasetProfile]:
        if not version_ids:
            return {}
        stmt = select(DatasetProfile).where(
            DatasetProfile.workspace_id == workspace_id,
            DatasetProfile.project_id == project_id,
            DatasetProfile.dataset_version_id.in_(version_ids),
        )
        return {p.dataset_version_id: p for p in db.scalars(stmt).all()}

    @staticmethod
    def list_cleaning_runs_for_dataset(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID | None = None,
    ) -> list[DatasetCleaningRun]:
        stmt = select(DatasetCleaningRun).where(
            DatasetCleaningRun.workspace_id == workspace_id,
            DatasetCleaningRun.project_id == project_id,
            DatasetCleaningRun.dataset_id == dataset_id,
        )
        if version_id is not None:
            stmt = stmt.where(DatasetCleaningRun.source_version_id == version_id)
        return list(db.scalars(stmt.order_by(desc(DatasetCleaningRun.created_at))).all())

    @staticmethod
    def list_analyses_for_dataset(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID | None = None,
    ) -> list[DatasetAnalysis]:
        stmt = select(DatasetAnalysis).where(
            DatasetAnalysis.workspace_id == workspace_id,
            DatasetAnalysis.project_id == project_id,
            DatasetAnalysis.dataset_id == dataset_id,
        )
        if version_id is not None:
            stmt = stmt.where(DatasetAnalysis.source_version_id == version_id)
        return list(db.scalars(stmt.order_by(desc(DatasetAnalysis.created_at))).all())

    @staticmethod
    def list_widget_bindings_with_dashboards(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID | None = None,
    ) -> list[tuple[DashboardWidget, Dashboard]]:
        stmt = (
            select(DashboardWidget, Dashboard)
            .join(
                Dashboard,
                (DashboardWidget.workspace_id == Dashboard.workspace_id)
                & (DashboardWidget.project_id == Dashboard.project_id)
                & (DashboardWidget.dashboard_id == Dashboard.id),
            )
            .where(
                DashboardWidget.workspace_id == workspace_id,
                DashboardWidget.project_id == project_id,
                DashboardWidget.dataset_id == dataset_id,
            )
        )
        if version_id is not None:
            stmt = stmt.where(DashboardWidget.dataset_version_id == version_id)
        return [(row[0], row[1]) for row in db.execute(stmt).all()]

    @staticmethod
    def list_published_revisions_in_project(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
    ) -> list[tuple[DashboardRevision, Dashboard]]:
        """Fetch published revisions inside a project in a single join (no N+1)."""
        stmt = (
            select(DashboardRevision, Dashboard)
            .join(
                Dashboard,
                (DashboardRevision.workspace_id == Dashboard.workspace_id)
                & (DashboardRevision.project_id == Dashboard.project_id)
                & (DashboardRevision.dashboard_id == Dashboard.id),
            )
            .where(
                DashboardRevision.workspace_id == workspace_id,
                DashboardRevision.project_id == project_id,
                DashboardRevision.is_published_snapshot.is_(True),
            )
            .order_by(desc(DashboardRevision.published_at))
        )
        return [(row[0], row[1]) for row in db.execute(stmt).all()]
