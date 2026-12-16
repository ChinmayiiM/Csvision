"""Repository for tenant-scoped DatasetAnalysis persistence and history queries."""

from __future__ import annotations

import uuid

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.models.dataset_analysis import DatasetAnalysis
from app.models.enums import AnalysisStatus, AnalysisType


class AnalyticsRepository:
    """Data-access layer for persisted analytical executions and history."""

    @staticmethod
    def get_analysis_by_id(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_id: uuid.UUID,
        analysis_id: uuid.UUID,
    ) -> DatasetAnalysis | None:
        stmt = select(DatasetAnalysis).where(
            DatasetAnalysis.workspace_id == workspace_id,
            DatasetAnalysis.project_id == project_id,
            DatasetAnalysis.dataset_id == dataset_id,
            DatasetAnalysis.id == analysis_id,
        )
        return db.scalar(stmt)

    @staticmethod
    def get_analysis_by_idempotency(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_id: uuid.UUID,
        idempotency_key: str,
    ) -> DatasetAnalysis | None:
        stmt = select(DatasetAnalysis).where(
            DatasetAnalysis.workspace_id == workspace_id,
            DatasetAnalysis.project_id == project_id,
            DatasetAnalysis.dataset_id == dataset_id,
            DatasetAnalysis.idempotency_key == idempotency_key,
        )
        return db.scalar(stmt)

    @staticmethod
    def get_active_analysis_for_config(
        db: Session,
        *,
        source_version_id: uuid.UUID,
        config_hash: str,
    ) -> DatasetAnalysis | None:
        stmt = select(DatasetAnalysis).where(
            DatasetAnalysis.source_version_id == source_version_id,
            DatasetAnalysis.config_hash == config_hash,
            DatasetAnalysis.status.in_([AnalysisStatus.PENDING, AnalysisStatus.PROCESSING]),
        )
        return db.scalar(stmt)

    @staticmethod
    def get_latest_completed_by_config(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_id: uuid.UUID,
        source_version_id: uuid.UUID,
        config_hash: str,
    ) -> DatasetAnalysis | None:
        stmt = (
            select(DatasetAnalysis)
            .where(
                DatasetAnalysis.workspace_id == workspace_id,
                DatasetAnalysis.project_id == project_id,
                DatasetAnalysis.dataset_id == dataset_id,
                DatasetAnalysis.source_version_id == source_version_id,
                DatasetAnalysis.config_hash == config_hash,
                DatasetAnalysis.status == AnalysisStatus.COMPLETED,
            )
            .order_by(desc(DatasetAnalysis.completed_at), desc(DatasetAnalysis.created_at))
            .limit(1)
        )
        return db.scalar(stmt)

    @staticmethod
    def list_analyses(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_id: uuid.UUID,
        source_version_id: uuid.UUID | None = None,
        source_cleaning_run_id: uuid.UUID | None = None,
        analysis_type: AnalysisType | None = None,
        status: AnalysisStatus | None = None,
        completed_only: bool = False,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[DatasetAnalysis], int]:
        base_stmt = select(DatasetAnalysis).where(
            DatasetAnalysis.workspace_id == workspace_id,
            DatasetAnalysis.project_id == project_id,
            DatasetAnalysis.dataset_id == dataset_id,
        )
        if source_version_id is not None:
            base_stmt = base_stmt.where(DatasetAnalysis.source_version_id == source_version_id)
        if source_cleaning_run_id is not None:
            base_stmt = base_stmt.where(
                DatasetAnalysis.source_cleaning_run_id == source_cleaning_run_id
            )
        if analysis_type is not None:
            base_stmt = base_stmt.where(DatasetAnalysis.analysis_type == analysis_type)
        if completed_only:
            base_stmt = base_stmt.where(DatasetAnalysis.status == AnalysisStatus.COMPLETED)
        elif status is not None:
            base_stmt = base_stmt.where(DatasetAnalysis.status == status)

        total_stmt = select(func.count()).select_from(base_stmt.subquery())
        total = int(db.scalar(total_stmt) or 0)

        items_stmt = (
            base_stmt.order_by(desc(DatasetAnalysis.created_at)).limit(limit).offset(offset)
        )
        return list(db.scalars(items_stmt).all()), total

    @staticmethod
    def create_analysis(db: Session, analysis: DatasetAnalysis) -> DatasetAnalysis:
        db.add(analysis)
        db.flush()
        return analysis
