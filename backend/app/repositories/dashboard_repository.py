"""Repository for tenant-scoped Dashboards, DashboardWidgets, and DashboardRevisions."""

from __future__ import annotations

import uuid

from sqlalchemy import asc, desc, func, select
from sqlalchemy.orm import Session, selectinload

from app.models.dashboard import Dashboard
from app.models.dashboard_revision import DashboardRevision
from app.models.dashboard_widget import DashboardWidget
from app.models.enums import DashboardStatus


class DashboardRepository:
    """Data-access layer for dashboards, widgets, and immutable revision snapshots."""

    @staticmethod
    def get_dashboard_by_id(
        db: Session,
        dashboard_id: uuid.UUID,
        *,
        for_update: bool = False,
        include_widgets: bool = False,
    ) -> Dashboard | None:
        stmt = select(Dashboard).where(Dashboard.id == dashboard_id)
        if include_widgets:
            stmt = stmt.options(selectinload(Dashboard.widgets))
        if for_update:
            stmt = stmt.with_for_update()
        return db.scalar(stmt)

    @staticmethod
    def get_active_by_normalized_name(
        db: Session,
        *,
        project_id: uuid.UUID,
        name_normalized: str,
        exclude_dashboard_id: uuid.UUID | None = None,
    ) -> Dashboard | None:
        stmt = select(Dashboard).where(
            Dashboard.project_id == project_id,
            Dashboard.name_normalized == name_normalized,
            Dashboard.status != DashboardStatus.ARCHIVED,
        )
        if exclude_dashboard_id is not None:
            stmt = stmt.where(Dashboard.id != exclude_dashboard_id)
        return db.scalar(stmt)

    @staticmethod
    def list_dashboards(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        status: DashboardStatus | None = None,
        published_only: bool = False,
        search: str | None = None,
        sort_by: str = "updated_at",
        sort_order: str = "desc",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Dashboard], int]:
        base_stmt = select(Dashboard).where(
            Dashboard.workspace_id == workspace_id,
            Dashboard.project_id == project_id,
        )
        if published_only:
            base_stmt = base_stmt.where(Dashboard.status == DashboardStatus.PUBLISHED)
        elif status is not None:
            base_stmt = base_stmt.where(Dashboard.status == status)

        if search and search.strip():
            needle = f"%{search.strip().lower()}%"
            base_stmt = base_stmt.where(Dashboard.name_normalized.like(needle))

        total_stmt = select(func.count()).select_from(base_stmt.subquery())
        total = int(db.scalar(total_stmt) or 0)

        sort_column = {
            "name": Dashboard.name_normalized,
            "created_at": Dashboard.created_at,
            "updated_at": Dashboard.updated_at,
            "published_at": Dashboard.published_at,
        }.get(sort_by, Dashboard.updated_at)
        order_fn = asc if sort_order == "asc" else desc

        items_stmt = base_stmt.order_by(order_fn(sort_column)).limit(limit).offset(offset)
        return list(db.scalars(items_stmt).all()), total

    @staticmethod
    def create_dashboard(db: Session, dashboard: Dashboard) -> Dashboard:
        db.add(dashboard)
        db.flush()
        return dashboard

    @staticmethod
    def list_widgets(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dashboard_id: uuid.UUID,
        visible_only: bool = False,
    ) -> list[DashboardWidget]:
        stmt = select(DashboardWidget).where(
            DashboardWidget.workspace_id == workspace_id,
            DashboardWidget.project_id == project_id,
            DashboardWidget.dashboard_id == dashboard_id,
        )
        if visible_only:
            stmt = stmt.where(DashboardWidget.is_visible.is_(True))
        stmt = stmt.order_by(DashboardWidget.display_order.asc(), DashboardWidget.created_at.asc())
        return list(db.scalars(stmt).all())

    @staticmethod
    def get_widget_by_id(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dashboard_id: uuid.UUID,
        widget_id: uuid.UUID,
    ) -> DashboardWidget | None:
        stmt = select(DashboardWidget).where(
            DashboardWidget.workspace_id == workspace_id,
            DashboardWidget.project_id == project_id,
            DashboardWidget.dashboard_id == dashboard_id,
            DashboardWidget.id == widget_id,
        )
        return db.scalar(stmt)

    @staticmethod
    def create_widgets(db: Session, widgets: list[DashboardWidget]) -> list[DashboardWidget]:
        if widgets:
            db.add_all(widgets)
            db.flush()
        return widgets

    @staticmethod
    def delete_widget(db: Session, widget: DashboardWidget) -> None:
        db.delete(widget)
        db.flush()

    @staticmethod
    def get_revision_by_id(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dashboard_id: uuid.UUID,
        revision_id: uuid.UUID,
    ) -> DashboardRevision | None:
        stmt = select(DashboardRevision).where(
            DashboardRevision.workspace_id == workspace_id,
            DashboardRevision.project_id == project_id,
            DashboardRevision.dashboard_id == dashboard_id,
            DashboardRevision.id == revision_id,
        )
        return db.scalar(stmt)

    @staticmethod
    def get_latest_revision_number(db: Session, dashboard_id: uuid.UUID) -> int:
        stmt = select(func.max(DashboardRevision.revision_number)).where(
            DashboardRevision.dashboard_id == dashboard_id
        )
        return int(db.scalar(stmt) or 0)

    @staticmethod
    def list_revisions(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dashboard_id: uuid.UUID,
        published_only: bool = False,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[DashboardRevision], int]:
        base_stmt = select(DashboardRevision).where(
            DashboardRevision.workspace_id == workspace_id,
            DashboardRevision.project_id == project_id,
            DashboardRevision.dashboard_id == dashboard_id,
        )
        if published_only:
            base_stmt = base_stmt.where(DashboardRevision.is_published_snapshot.is_(True))

        total_stmt = select(func.count()).select_from(base_stmt.subquery())
        total = int(db.scalar(total_stmt) or 0)

        items_stmt = (
            base_stmt.order_by(desc(DashboardRevision.revision_number)).limit(limit).offset(offset)
        )
        return list(db.scalars(items_stmt).all()), total

    @staticmethod
    def create_revision(db: Session, revision: DashboardRevision) -> DashboardRevision:
        db.add(revision)
        db.flush()
        return revision
