"""Repository for workspace- and project-scoped Dataset, DatasetVersion, and Job models."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import asc, desc, func, or_, select
from sqlalchemy.orm import Session

from app.models.dataset import Dataset
from app.models.dataset_job import DatasetProcessingJob
from app.models.dataset_version import DatasetVersion
from app.models.enums import (
    DatasetStatus,
    JobStatus,
    VersionLifecycleStatus,
    VersionProcessingStatus,
)


class DatasetRepository:
    """Data-access layer enforcing workspace and project scoping on all dataset entities."""

    @staticmethod
    def get_dataset_by_id(db: Session, dataset_id: uuid.UUID) -> Dataset | None:
        return db.get(Dataset, dataset_id)

    @staticmethod
    def get_dataset_in_project(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_id: uuid.UUID,
        for_update: bool = False,
    ) -> Dataset | None:
        stmt = select(Dataset).where(
            Dataset.workspace_id == workspace_id,
            Dataset.project_id == project_id,
            Dataset.id == dataset_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return db.scalar(stmt)

    @staticmethod
    def get_dataset_by_name(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        name: str,
    ) -> Dataset | None:
        stmt = select(Dataset).where(
            Dataset.workspace_id == workspace_id,
            Dataset.project_id == project_id,
            func.lower(Dataset.name) == " ".join(name.strip().split()).lower(),
        )
        return db.scalar(stmt)

    @staticmethod
    def list_datasets_in_project(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        status: DatasetStatus | None = None,
        search: str | None = None,
        sort_by: str = "created_at",
        sort_order: str = "desc",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Dataset], int]:
        base_stmt = select(Dataset).where(
            Dataset.workspace_id == workspace_id,
            Dataset.project_id == project_id,
        )
        if status is not None:
            base_stmt = base_stmt.where(Dataset.status == status)
        if search:
            pattern = f"%{search.strip().lower()}%"
            base_stmt = base_stmt.where(
                or_(
                    func.lower(Dataset.name).like(pattern),
                    func.lower(func.coalesce(Dataset.description, "")).like(pattern),
                )
            )

        total_stmt = select(func.count()).select_from(base_stmt.subquery())
        total = int(db.scalar(total_stmt) or 0)

        sort_map = {
            "name": Dataset.name,
            "updated_at": Dataset.updated_at,
            "created_at": Dataset.created_at,
        }
        sort_col = sort_map.get(sort_by, Dataset.created_at)
        order_expr = asc(sort_col) if sort_order == "asc" else desc(sort_col)
        items_stmt = base_stmt.order_by(order_expr, asc(Dataset.id)).limit(limit).offset(offset)
        return list(db.scalars(items_stmt).all()), total

    @staticmethod
    def create_dataset(
        db: Session,
        *,
        dataset_id: uuid.UUID | None = None,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        name: str,
        description: str | None,
        created_by: uuid.UUID,
        status: DatasetStatus = DatasetStatus.ACTIVE,
    ) -> Dataset:
        dataset = Dataset(
            id=dataset_id or uuid.uuid4(),
            workspace_id=workspace_id,
            project_id=project_id,
            name=" ".join(name.strip().split()),
            description=description.strip() if description else None,
            status=status,
            created_by=created_by,
        )
        db.add(dataset)
        db.flush()
        return dataset

    @staticmethod
    def get_next_version_number(db: Session, dataset_id: uuid.UUID) -> int:
        stmt = select(func.max(DatasetVersion.version_number)).where(
            DatasetVersion.dataset_id == dataset_id
        )
        current_max = db.scalar(stmt)
        return int(current_max or 0) + 1

    @staticmethod
    def get_completed_version_by_checksum(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_id: uuid.UUID,
        checksum_sha256: str,
    ) -> DatasetVersion | None:
        stmt = select(DatasetVersion).where(
            DatasetVersion.workspace_id == workspace_id,
            DatasetVersion.project_id == project_id,
            DatasetVersion.dataset_id == dataset_id,
            DatasetVersion.checksum_sha256 == checksum_sha256,
            DatasetVersion.processing_status == VersionProcessingStatus.COMPLETED,
        )
        return db.scalar(stmt)

    @staticmethod
    def list_versions_for_dataset(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_id: uuid.UUID,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[DatasetVersion], int]:
        base_stmt = select(DatasetVersion).where(
            DatasetVersion.workspace_id == workspace_id,
            DatasetVersion.project_id == project_id,
            DatasetVersion.dataset_id == dataset_id,
        )
        total_stmt = select(func.count()).select_from(base_stmt.subquery())
        total = int(db.scalar(total_stmt) or 0)

        items_stmt = (
            base_stmt.order_by(desc(DatasetVersion.version_number)).limit(limit).offset(offset)
        )
        return list(db.scalars(items_stmt).all()), total

    @staticmethod
    def get_latest_completed_version(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_id: uuid.UUID,
    ) -> DatasetVersion | None:
        stmt = (
            select(DatasetVersion)
            .where(
                DatasetVersion.workspace_id == workspace_id,
                DatasetVersion.project_id == project_id,
                DatasetVersion.dataset_id == dataset_id,
                DatasetVersion.processing_status == VersionProcessingStatus.COMPLETED,
            )
            .order_by(desc(DatasetVersion.version_number))
            .limit(1)
        )
        return db.scalar(stmt)

    @staticmethod
    def list_completed_versions_for_datasets(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_ids: list[uuid.UUID],
    ) -> list[DatasetVersion]:
        if not dataset_ids:
            return []
        stmt = (
            select(DatasetVersion)
            .where(
                DatasetVersion.workspace_id == workspace_id,
                DatasetVersion.project_id == project_id,
                DatasetVersion.dataset_id.in_(dataset_ids),
                DatasetVersion.processing_status == VersionProcessingStatus.COMPLETED,
            )
            .order_by(DatasetVersion.dataset_id.asc(), desc(DatasetVersion.version_number))
        )
        return list(db.scalars(stmt).all())

    @staticmethod
    def get_version_in_dataset(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID,
        for_update: bool = False,
    ) -> DatasetVersion | None:
        stmt = select(DatasetVersion).where(
            DatasetVersion.workspace_id == workspace_id,
            DatasetVersion.project_id == project_id,
            DatasetVersion.dataset_id == dataset_id,
            DatasetVersion.id == version_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return db.scalar(stmt)

    @staticmethod
    def get_active_version_in_dataset(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_id: uuid.UUID,
        for_update: bool = False,
    ) -> DatasetVersion | None:
        stmt = select(DatasetVersion).where(
            DatasetVersion.workspace_id == workspace_id,
            DatasetVersion.project_id == project_id,
            DatasetVersion.dataset_id == dataset_id,
            DatasetVersion.lifecycle_status == VersionLifecycleStatus.ACTIVE,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return db.scalar(stmt)

    @staticmethod
    def create_version(
        db: Session,
        *,
        version_id: uuid.UUID | None = None,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_id: uuid.UUID,
        version_number: int,
        original_filename: str,
        raw_storage_key: str,
        analytical_storage_key: str | None,
        file_size: int,
        checksum_sha256: str,
        detected_encoding: str,
        detected_delimiter: str,
        has_header: bool,
        row_count: int | None,
        column_count: int | None,
        schema_metadata: dict[str, Any] | None,
        warnings_metadata: list[dict[str, Any]] | None,
        processing_status: VersionProcessingStatus,
        lifecycle_status: VersionLifecycleStatus = VersionLifecycleStatus.READY,
        created_by: uuid.UUID,
    ) -> DatasetVersion:
        version = DatasetVersion(
            id=version_id or uuid.uuid4(),
            workspace_id=workspace_id,
            project_id=project_id,
            dataset_id=dataset_id,
            version_number=version_number,
            original_filename=original_filename,
            raw_storage_key=raw_storage_key,
            analytical_storage_key=analytical_storage_key,
            file_size=file_size,
            checksum_sha256=checksum_sha256,
            detected_encoding=detected_encoding,
            detected_delimiter=detected_delimiter,
            has_header=has_header,
            row_count=row_count,
            column_count=column_count,
            schema_metadata=schema_metadata,
            warnings_metadata=warnings_metadata,
            processing_status=processing_status,
            lifecycle_status=lifecycle_status,
            created_by=created_by,
        )
        db.add(version)
        db.flush()
        return version

    @staticmethod
    def get_job_by_id(db: Session, job_id: uuid.UUID) -> DatasetProcessingJob | None:
        return db.get(DatasetProcessingJob, job_id)

    @staticmethod
    def list_jobs_for_dataset(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_id: uuid.UUID,
        status: JobStatus | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[DatasetProcessingJob], int]:
        base_stmt = select(DatasetProcessingJob).where(
            DatasetProcessingJob.workspace_id == workspace_id,
            DatasetProcessingJob.project_id == project_id,
            DatasetProcessingJob.dataset_id == dataset_id,
        )
        if status is not None:
            base_stmt = base_stmt.where(DatasetProcessingJob.status == status)

        total_stmt = select(func.count()).select_from(base_stmt.subquery())
        total = int(db.scalar(total_stmt) or 0)

        items_stmt = (
            base_stmt.order_by(desc(DatasetProcessingJob.created_at)).limit(limit).offset(offset)
        )
        return list(db.scalars(items_stmt).all()), total

    @staticmethod
    def create_job(
        db: Session,
        *,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID,
        dataset_id: uuid.UUID | None,
        dataset_version_id: uuid.UUID | None,
        status: JobStatus,
        progress: int,
        error_code: str | None = None,
        error_message: str | None = None,
        started_at: datetime | None = None,
        completed_at: datetime | None = None,
        created_by: uuid.UUID,
    ) -> DatasetProcessingJob:
        job = DatasetProcessingJob(
            workspace_id=workspace_id,
            project_id=project_id,
            dataset_id=dataset_id,
            dataset_version_id=dataset_version_id,
            status=status,
            progress=progress,
            error_code=error_code,
            error_message=error_message,
            started_at=started_at,
            completed_at=completed_at,
            created_by=created_by,
        )
        db.add(job)
        db.flush()
        return job
