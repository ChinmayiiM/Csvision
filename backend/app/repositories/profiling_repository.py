"""Repository for tenant-scoped DatasetProfile and DatasetCleaningRun models."""

from __future__ import annotations

import uuid

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.models.dataset_cleaning_run import DatasetCleaningRun
from app.models.dataset_profile import DatasetProfile
from app.models.enums import CleaningRunStatus


class ProfilingRepository:
    """Data-access layer for dataset version profiles and non-destructive cleaning runs."""

    @staticmethod
    def get_profile_by_version(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID,
    ) -> DatasetProfile | None:
        stmt = select(DatasetProfile).where(
            DatasetProfile.workspace_id == workspace_id,
            DatasetProfile.project_id == project_id,
            DatasetProfile.dataset_id == dataset_id,
            DatasetProfile.dataset_version_id == version_id,
        )
        return db.scalar(stmt)

    @staticmethod
    def create_profile(db: Session, profile: DatasetProfile) -> DatasetProfile:
        db.add(profile)
        db.flush()
        return profile

    @staticmethod
    def get_cleaning_run_by_id(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_id: uuid.UUID,
        run_id: uuid.UUID,
    ) -> DatasetCleaningRun | None:
        stmt = select(DatasetCleaningRun).where(
            DatasetCleaningRun.workspace_id == workspace_id,
            DatasetCleaningRun.project_id == project_id,
            DatasetCleaningRun.dataset_id == dataset_id,
            DatasetCleaningRun.id == run_id,
        )
        return db.scalar(stmt)

    @staticmethod
    def get_cleaning_run_by_idempotency(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_id: uuid.UUID,
        source_version_id: uuid.UUID,
        idempotency_key: str,
    ) -> DatasetCleaningRun | None:
        stmt = select(DatasetCleaningRun).where(
            DatasetCleaningRun.workspace_id == workspace_id,
            DatasetCleaningRun.project_id == project_id,
            DatasetCleaningRun.dataset_id == dataset_id,
            DatasetCleaningRun.source_version_id == source_version_id,
            DatasetCleaningRun.idempotency_key == idempotency_key,
        )
        return db.scalar(stmt)

    @staticmethod
    def get_active_cleaning_run_for_config(
        db: Session,
        *,
        source_version_id: uuid.UUID,
        config_hash: str,
    ) -> DatasetCleaningRun | None:
        stmt = select(DatasetCleaningRun).where(
            DatasetCleaningRun.source_version_id == source_version_id,
            DatasetCleaningRun.config_hash == config_hash,
            DatasetCleaningRun.status.in_(
                [CleaningRunStatus.PENDING, CleaningRunStatus.PROCESSING]
            ),
        )
        return db.scalar(stmt)

    @staticmethod
    def list_cleaning_runs(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_id: uuid.UUID,
        source_version_id: uuid.UUID | None = None,
        status: CleaningRunStatus | None = None,
        completed_only: bool = False,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[DatasetCleaningRun], int]:
        base_stmt = select(DatasetCleaningRun).where(
            DatasetCleaningRun.workspace_id == workspace_id,
            DatasetCleaningRun.project_id == project_id,
            DatasetCleaningRun.dataset_id == dataset_id,
        )
        if source_version_id is not None:
            base_stmt = base_stmt.where(DatasetCleaningRun.source_version_id == source_version_id)
        if completed_only:
            base_stmt = base_stmt.where(DatasetCleaningRun.status == CleaningRunStatus.COMPLETED)
        elif status is not None:
            base_stmt = base_stmt.where(DatasetCleaningRun.status == status)

        total_stmt = select(func.count()).select_from(base_stmt.subquery())
        total = int(db.scalar(total_stmt) or 0)

        items_stmt = (
            base_stmt.order_by(desc(DatasetCleaningRun.created_at)).limit(limit).offset(offset)
        )
        return list(db.scalars(items_stmt).all()), total

    @staticmethod
    def create_cleaning_run(db: Session, run: DatasetCleaningRun) -> DatasetCleaningRun:
        db.add(run)
        db.flush()
        return run

    @staticmethod
    def list_completed_runs_for_datasets(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_ids: list[uuid.UUID],
    ) -> list[DatasetCleaningRun]:
        if not dataset_ids:
            return []
        stmt = (
            select(DatasetCleaningRun)
            .where(
                DatasetCleaningRun.workspace_id == workspace_id,
                DatasetCleaningRun.project_id == project_id,
                DatasetCleaningRun.dataset_id.in_(dataset_ids),
                DatasetCleaningRun.status == CleaningRunStatus.COMPLETED,
            )
            .order_by(desc(DatasetCleaningRun.created_at))
        )
        return list(db.scalars(stmt).all())
