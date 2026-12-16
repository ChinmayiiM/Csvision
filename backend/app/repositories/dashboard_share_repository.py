"""Repository for tenant-scoped revocable DashboardShare persistence."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models.dashboard_share import DashboardShare
from app.models.enums import DashboardShareStatus


class DashboardShareRepository:
    """Data-access layer for capability-based dashboard shares."""

    @staticmethod
    def create_share(db: Session, share: DashboardShare) -> DashboardShare:
        db.add(share)
        db.flush()
        return share

    @staticmethod
    def get_by_id_in_dashboard(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dashboard_id: uuid.UUID,
        share_id: uuid.UUID,
        for_update: bool = False,
    ) -> DashboardShare | None:
        stmt = select(DashboardShare).where(
            DashboardShare.workspace_id == workspace_id,
            DashboardShare.project_id == project_id,
            DashboardShare.dashboard_id == dashboard_id,
            DashboardShare.id == share_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return db.scalar(stmt)

    @staticmethod
    def list_for_dashboard(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dashboard_id: uuid.UUID,
        status: DashboardShareStatus | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[DashboardShare], int]:
        stmt = select(DashboardShare).where(
            DashboardShare.workspace_id == workspace_id,
            DashboardShare.project_id == project_id,
            DashboardShare.dashboard_id == dashboard_id,
        )
        if status is not None:
            stmt = stmt.where(DashboardShare.status == status)

        total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
        items = list(
            db.scalars(
                stmt.order_by(DashboardShare.created_at.desc()).limit(limit).offset(offset)
            ).all()
        )
        return items, total

    @staticmethod
    def get_by_token_hash(db: Session, token_hash: str) -> DashboardShare | None:
        stmt = select(DashboardShare).where(DashboardShare.token_hash == token_hash)
        return db.scalar(stmt)

    @staticmethod
    def increment_access_count_if_allowed(
        db: Session,
        *,
        share_id: uuid.UUID,
        now: datetime,
    ) -> int:
        """Atomically record access while strictly honoring optional max_accesses."""
        stmt = (
            update(DashboardShare)
            .where(
                DashboardShare.id == share_id,
                DashboardShare.status == DashboardShareStatus.ACTIVE,
                (DashboardShare.expires_at.is_(None)) | (DashboardShare.expires_at > now),
                (DashboardShare.max_accesses.is_(None))
                | (DashboardShare.access_count < DashboardShare.max_accesses),
            )
            .values(
                access_count=DashboardShare.access_count + 1,
                last_accessed_at=now,
                updated_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        res = db.execute(stmt)
        return int(res.rowcount or 0)
