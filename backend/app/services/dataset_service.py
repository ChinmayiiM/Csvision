"""Dataset preview, ingestion orchestration, and metadata retrieval service."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from fastapi import UploadFile
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.models.dataset import Dataset
from app.models.dataset_job import DatasetProcessingJob
from app.models.dataset_lifecycle_event import DatasetLifecycleEvent
from app.models.dataset_version import DatasetVersion
from app.models.enums import (
    DatasetStatus,
    JobStatus,
    LifecycleEventType,
    VersionLifecycleStatus,
    VersionProcessingStatus,
)
from app.repositories.dataset_lifecycle_repository import DatasetLifecycleRepository
from app.repositories.dataset_repository import DatasetRepository
from app.services.analytical_converter import convert_csv_to_parquet
from app.services.csv_detector import CsvDiagnostic, inspect_and_sample_csv
from app.services.permission_service import ActorIdentity, ProjectPermission
from app.services.scoping_service import resolve_project_access
from app.services.type_inference import InferredColumnSchema, infer_dataset_schema
from app.storage.base import StorageBackend, build_tenant_storage_key
from app.utils.file_validation import stream_upload_to_tempfile

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PreviewResult:
    """In-memory inspection response for /datasets/preview (not persisted)."""

    filename: str
    detected_encoding: str
    detected_delimiter: str
    has_header: bool
    column_count: int
    row_count_sampled: int
    sample_rows: list[dict[str, str]]
    schema: list[InferredColumnSchema]
    warnings: list[CsvDiagnostic]
    errors: list[CsvDiagnostic]
    can_import: bool


@dataclass(frozen=True, slots=True)
class UploadOutcome:
    """Result returned after accepting and persisting a dataset version."""

    dataset: Dataset
    version: DatasetVersion
    job: DatasetProcessingJob


def _safe_error_summary(errors: list[CsvDiagnostic]) -> tuple[str, str]:
    if not errors:
        return "INGESTION_FAILED", "CSV ingestion failed validation."
    first = errors[0]
    return first.code, first.message


def _record_failed_job(
    db: Session,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    dataset_id: uuid.UUID | None,
    error_code: str,
    error_message: str,
    started_at: datetime,
    created_by: uuid.UUID,
) -> DatasetProcessingJob:
    """Persist a traceable FAILED processing job without exposing stack traces."""
    job = DatasetRepository.create_job(
        db,
        workspace_id=workspace_id,
        project_id=project_id,
        dataset_id=dataset_id,
        dataset_version_id=None,
        status=JobStatus.FAILED,
        progress=0,
        error_code=error_code[:64],
        error_message=error_message,
        started_at=started_at,
        completed_at=datetime.now(UTC),
        created_by=created_by,
    )
    db.commit()
    db.refresh(job)
    return job


class DatasetService:
    """Domain-agnostic CSV preview, ingestion, and metadata query orchestration."""

    @staticmethod
    async def preview_csv(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        project_id: uuid.UUID,
        upload_file: UploadFile,
        *,
        encoding: str | None = None,
        delimiter: str | None = None,
        has_header: bool | None = None,
    ) -> PreviewResult:
        resolve_project_access(
            db,
            actor,
            project_id,
            permission=ProjectPermission.UPLOAD_DATASET,
        )

        streamed = await stream_upload_to_tempfile(
            upload_file,
            temp_dir=settings.CSV_TEMP_DIR,
            max_bytes=settings.CSV_MAX_FILE_SIZE_BYTES,
        )
        try:
            inspection = inspect_and_sample_csv(
                streamed.temp_path,
                explicit_encoding=encoding,
                explicit_delimiter=delimiter,
                explicit_has_header=has_header,
                max_rows=settings.CSV_MAX_ROWS,
                max_columns=settings.CSV_MAX_COLUMNS,
                sample_rows=settings.CSV_SAMPLE_ROWS,
                inference_sample_rows=settings.CSV_INFERENCE_SAMPLE_ROWS,
            )
            schema = (
                infer_dataset_schema(inspection.column_names, inspection.inference_columns)
                if inspection.column_names
                else []
            )
            return PreviewResult(
                filename=streamed.original_filename,
                detected_encoding=inspection.detected_encoding,
                detected_delimiter=inspection.detected_delimiter,
                has_header=inspection.has_header,
                column_count=inspection.column_count,
                row_count_sampled=len(inspection.sample_rows),
                sample_rows=inspection.sample_rows,
                schema=schema,
                warnings=inspection.warnings,
                errors=inspection.errors,
                can_import=inspection.is_valid,
            )
        finally:
            streamed.temp_path.unlink(missing_ok=True)

    @staticmethod
    async def upload_csv(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        project_id: uuid.UUID,
        upload_file: UploadFile,
        *,
        name: str | None = None,
        description: str | None = None,
        dataset_id: uuid.UUID | None = None,
        encoding: str | None = None,
        delimiter: str | None = None,
        has_header: bool | None = None,
    ) -> UploadOutcome:
        context = resolve_project_access(
            db,
            actor,
            project_id,
            permission=ProjectPermission.UPLOAD_DATASET,
        )
        workspace_id = context.workspace.id

        existing_dataset: Dataset | None = None
        cleaned_name: str | None = None
        if dataset_id is not None:
            existing_dataset = DatasetRepository.get_dataset_in_project(
                db,
                workspace_id=workspace_id,
                project_id=project_id,
                dataset_id=dataset_id,
                for_update=True,
            )
            if existing_dataset is None:
                raise NotFoundError("Target dataset not found in this project.")
            if existing_dataset.status != DatasetStatus.ACTIVE:
                raise ConflictError(
                    "Cannot upload a new version to an archived dataset.",
                    details={"code": "DATASET_ARCHIVED"},
                )
        else:
            if not name or len(" ".join(name.strip().split())) < 2:
                raise ValidationError(
                    "Dataset name (at least 2 characters) is required when creating a dataset.",
                    details={"field": "name"},
                )
            cleaned_name = " ".join(name.strip().split())
            if len(cleaned_name) > 150:
                raise ValidationError(
                    "Dataset name must not exceed 150 characters.",
                    details={"field": "name"},
                )
            if (
                DatasetRepository.get_dataset_by_name(
                    db,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    name=cleaned_name,
                )
                is not None
            ):
                raise ConflictError(
                    f"Dataset '{cleaned_name}' already exists in this project.",
                    details={"field": "name"},
                )

        started_at = datetime.now(UTC)
        streamed = await stream_upload_to_tempfile(
            upload_file,
            temp_dir=settings.CSV_TEMP_DIR,
            max_bytes=settings.CSV_MAX_FILE_SIZE_BYTES,
        )

        parquet_temp_path: Path | None = None
        persisted_keys: list[str] = []

        try:
            if existing_dataset is not None:
                dup = DatasetRepository.get_completed_version_by_checksum(
                    db,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    dataset_id=existing_dataset.id,
                    checksum_sha256=streamed.checksum_sha256,
                )
                if dup is not None:
                    raise ConflictError(
                        "An identical file with the same SHA-256 checksum already exists as a "
                        f"completed version (v{dup.version_number}) in this dataset.",
                        details={
                            "code": "DUPLICATE_DATASET_CHECKSUM",
                            "existing_version_id": str(dup.id),
                            "version_number": dup.version_number,
                        },
                    )

            try:
                inspection = inspect_and_sample_csv(
                    streamed.temp_path,
                    explicit_encoding=encoding,
                    explicit_delimiter=delimiter,
                    explicit_has_header=has_header,
                    max_rows=settings.CSV_MAX_ROWS,
                    max_columns=settings.CSV_MAX_COLUMNS,
                    sample_rows=settings.CSV_SAMPLE_ROWS,
                    inference_sample_rows=settings.CSV_INFERENCE_SAMPLE_ROWS,
                )
            except ValidationError as exc:
                err_code = (
                    str(exc.details.get("code"))
                    if isinstance(exc.details, dict) and exc.details.get("code")
                    else "CSV_VALIDATION_ERROR"
                )
                failed_job = _record_failed_job(
                    db,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    dataset_id=existing_dataset.id if existing_dataset else None,
                    error_code=err_code,
                    error_message=exc.message,
                    started_at=started_at,
                    created_by=actor.user_id,
                )
                raise ValidationError(
                    exc.message,
                    details={"code": err_code, "job_id": str(failed_job.id)},
                ) from exc

            if not inspection.is_valid:
                err_code, err_msg = _safe_error_summary(inspection.errors)
                failed_job = _record_failed_job(
                    db,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    dataset_id=existing_dataset.id if existing_dataset else None,
                    error_code=err_code,
                    error_message=err_msg,
                    started_at=started_at,
                    created_by=actor.user_id,
                )
                raise ValidationError(
                    err_msg,
                    details={
                        "code": err_code,
                        "job_id": str(failed_job.id),
                        "errors": [
                            {
                                "code": err.code,
                                "message": err.message,
                                "row_number": err.row_number,
                                "column_name": err.column_name,
                            }
                            for err in inspection.errors
                        ],
                    },
                )

            inferred_schema = infer_dataset_schema(
                inspection.column_names,
                inspection.inference_columns,
            )

            try:
                conversion = convert_csv_to_parquet(
                    streamed.temp_path,
                    temp_dir=settings.CSV_TEMP_DIR,
                    encoding=inspection.detected_encoding,
                    delimiter=inspection.detected_delimiter,
                    has_header=inspection.has_header,
                    schema=inferred_schema,
                    chunk_rows=settings.CSV_CHUNK_ROWS,
                )
            except ValidationError as exc:
                err_code = (
                    str(exc.details.get("code"))
                    if isinstance(exc.details, dict) and exc.details.get("code")
                    else "PARQUET_CONVERSION_FAILED"
                )
                failed_job = _record_failed_job(
                    db,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    dataset_id=existing_dataset.id if existing_dataset else None,
                    error_code=err_code,
                    error_message=exc.message,
                    started_at=started_at,
                    created_by=actor.user_id,
                )
                raise ValidationError(
                    exc.message,
                    details={"code": err_code, "job_id": str(failed_job.id)},
                ) from exc

            parquet_temp_path = conversion.parquet_path
            target_dataset_id = existing_dataset.id if existing_dataset else uuid.uuid4()
            version_uuid = uuid.uuid4()
            version_number = (
                DatasetRepository.get_next_version_number(db, existing_dataset.id)
                if existing_dataset
                else 1
            )

            raw_storage_key = build_tenant_storage_key(
                str(workspace_id),
                str(project_id),
                "datasets",
                str(target_dataset_id),
                "versions",
                str(version_uuid),
                "raw.csv",
            )
            analytical_storage_key = build_tenant_storage_key(
                str(workspace_id),
                str(project_id),
                "datasets",
                str(target_dataset_id),
                "versions",
                str(version_uuid),
                "data.parquet",
            )

            with streamed.temp_path.open("rb") as raw_handle:
                raw_meta = storage.save_stream(
                    raw_storage_key,
                    raw_handle,
                    content_type="text/csv",
                    overwrite=False,
                )
                persisted_keys.append(raw_storage_key)

            with parquet_temp_path.open("rb") as pq_handle:
                storage.save_stream(
                    analytical_storage_key,
                    pq_handle,
                    content_type="application/vnd.apache.parquet",
                    overwrite=False,
                )
                persisted_keys.append(analytical_storage_key)

            schema_json = {
                "columns": [col.to_dict() for col in conversion.final_schema],
                "analytical_format": "parquet",
                "conversion_engine": conversion.engine_used,
            }
            warnings_json = [
                {
                    "code": w.code,
                    "message": w.message,
                    "row_number": w.row_number,
                    "column_name": w.column_name,
                }
                for w in inspection.warnings
            ]

            try:
                if existing_dataset is None:
                    dataset = DatasetRepository.create_dataset(
                        db,
                        dataset_id=target_dataset_id,
                        workspace_id=workspace_id,
                        project_id=project_id,
                        name=cleaned_name or "Dataset",
                        description=description,
                        created_by=actor.user_id,
                    )
                else:
                    dataset = existing_dataset

                version = DatasetRepository.create_version(
                    db,
                    version_id=version_uuid,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    dataset_id=dataset.id,
                    version_number=version_number,
                    original_filename=streamed.original_filename,
                    raw_storage_key=raw_storage_key,
                    analytical_storage_key=analytical_storage_key,
                    file_size=raw_meta.size_bytes,
                    checksum_sha256=raw_meta.sha256,
                    detected_encoding=inspection.detected_encoding,
                    detected_delimiter=inspection.detected_delimiter,
                    has_header=inspection.has_header,
                    row_count=conversion.row_count,
                    column_count=inspection.column_count,
                    schema_metadata=schema_json,
                    warnings_metadata=warnings_json,
                    processing_status=VersionProcessingStatus.COMPLETED,
                    lifecycle_status=VersionLifecycleStatus.READY,
                    created_by=actor.user_id,
                )
                job = DatasetRepository.create_job(
                    db,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    dataset_id=dataset.id,
                    dataset_version_id=version.id,
                    status=JobStatus.COMPLETED,
                    progress=100,
                    started_at=started_at,
                    completed_at=datetime.now(UTC),
                    created_by=actor.user_id,
                )
                if existing_dataset is None:
                    DatasetLifecycleRepository.create_event(
                        db,
                        DatasetLifecycleEvent(
                            id=uuid.uuid4(),
                            workspace_id=workspace_id,
                            project_id=project_id,
                            dataset_id=dataset.id,
                            version_id=None,
                            event_type=LifecycleEventType.DATASET_CREATED,
                            actor_id=actor.user_id,
                            reason="Dataset created via CSV upload",
                            previous_state={},
                            resulting_state={
                                "dataset_status": dataset.status.value,
                                "name": dataset.name,
                            },
                            metadata_json={"initial_version_number": version.version_number},
                        ),
                    )
                DatasetLifecycleRepository.create_event(
                    db,
                    DatasetLifecycleEvent(
                        id=uuid.uuid4(),
                        workspace_id=workspace_id,
                        project_id=project_id,
                        dataset_id=dataset.id,
                        version_id=version.id,
                        event_type=LifecycleEventType.VERSION_UPLOADED,
                        actor_id=actor.user_id,
                        reason=f"Ingested version v{version.version_number}",
                        previous_state={
                            "active_version_id": str(dataset.active_version_id)
                            if dataset.active_version_id
                            else None,
                        },
                        resulting_state={
                            "version_id": str(version.id),
                            "version_number": version.version_number,
                            "lifecycle_status": version.lifecycle_status.value,
                            "active_version_id": str(dataset.active_version_id)
                            if dataset.active_version_id
                            else None,
                        },
                        metadata_json={
                            "row_count": version.row_count,
                            "column_count": version.column_count,
                            "checksum_sha256": version.checksum_sha256,
                        },
                    ),
                )
                db.commit()
                db.refresh(dataset)
                db.refresh(version)
                db.refresh(job)
                return UploadOutcome(dataset=dataset, version=version, job=job)
            except IntegrityError as exc:
                db.rollback()
                raise ConflictError(
                    "Dataset or version conflict occurred while saving upload.",
                    details={"code": "DATASET_CONFLICT"},
                ) from exc
        except Exception:
            if db.in_transaction():
                db.rollback()
            for key in persisted_keys:
                try:
                    if storage.exists(key):
                        storage.delete(key)
                except Exception:
                    logger.warning("Cleanup error while removing temporary upload storage artifact")
            raise
        finally:
            streamed.temp_path.unlink(missing_ok=True)
            if parquet_temp_path is not None and parquet_temp_path.exists():
                parquet_temp_path.unlink(missing_ok=True)

    @staticmethod
    def list_datasets(
        db: Session,
        actor: ActorIdentity,
        project_id: uuid.UUID,
        *,
        status: DatasetStatus | None = None,
        search: str | None = None,
        sort_by: str = "created_at",
        sort_order: str = "desc",
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Dataset], int]:
        context = resolve_project_access(
            db,
            actor,
            project_id,
            permission=ProjectPermission.INSPECT_DATA,
        )
        return DatasetRepository.list_datasets_in_project(
            db,
            workspace_id=context.workspace.id,
            project_id=context.project.id,
            status=status,
            search=search,
            sort_by=sort_by,
            sort_order=sort_order,
            limit=limit,
            offset=offset,
        )

    @staticmethod
    def get_dataset(
        db: Session,
        actor: ActorIdentity,
        dataset_id: uuid.UUID,
    ) -> Dataset:
        dataset = DatasetRepository.get_dataset_by_id(db, dataset_id)
        if dataset is None:
            raise NotFoundError("Dataset not found.")
        resolve_project_access(
            db,
            actor,
            dataset.project_id,
            expected_workspace_id=dataset.workspace_id,
            permission=ProjectPermission.INSPECT_DATA,
        )
        return dataset

    @staticmethod
    def list_versions(
        db: Session,
        actor: ActorIdentity,
        dataset_id: uuid.UUID,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[DatasetVersion], int]:
        dataset = DatasetService.get_dataset(db, actor, dataset_id)
        return DatasetRepository.list_versions_for_dataset(
            db,
            workspace_id=dataset.workspace_id,
            project_id=dataset.project_id,
            dataset_id=dataset.id,
            limit=limit,
            offset=offset,
        )

    @staticmethod
    def get_version(
        db: Session,
        actor: ActorIdentity,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID,
    ) -> DatasetVersion:
        dataset = DatasetService.get_dataset(db, actor, dataset_id)
        version = DatasetRepository.get_version_in_dataset(
            db,
            workspace_id=dataset.workspace_id,
            project_id=dataset.project_id,
            dataset_id=dataset.id,
            version_id=version_id,
        )
        if version is None:
            raise NotFoundError("Dataset version not found.")
        return version

    @staticmethod
    def list_jobs(
        db: Session,
        actor: ActorIdentity,
        dataset_id: uuid.UUID,
        *,
        status: JobStatus | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[DatasetProcessingJob], int]:
        dataset = DatasetService.get_dataset(db, actor, dataset_id)
        return DatasetRepository.list_jobs_for_dataset(
            db,
            workspace_id=dataset.workspace_id,
            project_id=dataset.project_id,
            dataset_id=dataset.id,
            status=status,
            limit=limit,
            offset=offset,
        )

    @staticmethod
    def get_job(
        db: Session,
        actor: ActorIdentity,
        job_id: uuid.UUID,
    ) -> DatasetProcessingJob:
        job = DatasetRepository.get_job_by_id(db, job_id)
        if job is None:
            raise NotFoundError("Dataset processing job not found.")
        resolve_project_access(
            db,
            actor,
            job.project_id,
            expected_workspace_id=job.workspace_id,
            permission=ProjectPermission.VIEW_PROJECT,
        )
        return job
