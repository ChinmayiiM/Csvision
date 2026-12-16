"""Central orchestration, persistence, StorageBackend offload, and history service."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    StorageObjectNotFoundError,
    ValidationError,
)
from app.models.dataset_analysis import DatasetAnalysis
from app.models.enums import (
    AnalysisStatus,
    AnalysisType,
    DatasetStatus,
    ProjectRole,
    VersionLifecycleStatus,
)
from app.repositories.analytics_repository import AnalyticsRepository
from app.repositories.profiling_repository import ProfilingRepository
from app.schemas.analytics import (
    AutoAnalysisRequest,
    CategoricalAnalysisRequest,
    CorrelationAnalysisRequest,
    DistributionAnalysisRequest,
    GroupedAggregationRequest,
    NumericAnalysisRequest,
    OutlierAnalysisRequest,
    RelationshipDiscoveryRequest,
    TrendAnalysisRequest,
)
from app.services.aggregation_service import (
    run_categorical_analysis,
    run_grouped_aggregation,
    run_numeric_analysis,
)
from app.services.analytics_source import (
    ColumnDescriptor,
    ResolvedAnalyticalSource,
    inspect_parquet_descriptors,
    resolve_analytical_source,
)
from app.services.anomaly_service import run_outlier_analysis
from app.services.correlation_service import run_correlation_analysis
from app.services.distribution_service import run_distribution_analysis
from app.services.permission_service import ActorIdentity, ProjectPermission
from app.services.relationship_service import (
    classify_columns,
    run_auto_analysis,
    run_relationship_discovery,
)
from app.services.scoping_service import resolve_project_access
from app.services.trend_service import run_trend_analysis
from app.storage.base import StorageBackend, build_tenant_storage_key
from app.utils.duckdb_helpers import duckdb_connection, materialized_storage_file

logger = logging.getLogger(__name__)


def _canonical_analysis_hash(
    source: ResolvedAnalyticalSource,
    analysis_type: AnalysisType,
    config_dict: dict[str, Any],
) -> str:
    payload = {
        "source_version_id": str(source.version.id),
        "source_cleaning_run_id": str(source.cleaning_run.id) if source.cleaning_run else None,
        "source_checksum_sha256": source.source_checksum_sha256,
        "analysis_type": analysis_type.value,
        "config": config_dict,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class AnalyticsService:
    """Orchestrates validated analytical execution, persistence, lineage, and retrieval."""

    @staticmethod
    def _execute_analysis(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID,
        *,
        analysis_type: AnalysisType,
        request_model: BaseModel,
        default_name: str,
        runner: Callable[
            [
                duckdb.DuckDBPyConnection,
                Path,
                list[ColumnDescriptor],
                dict[str, ColumnDescriptor],
                ResolvedAnalyticalSource,
            ],
            dict[str, Any],
        ],
    ) -> dict[str, Any]:
        cleaning_run_id = getattr(request_model, "cleaning_run_id", None)
        save_result = bool(getattr(request_model, "save_result", True))
        idempotency_key = getattr(request_model, "idempotency_key", None)
        analysis_name = getattr(request_model, "analysis_name", None) or default_name

        source = resolve_analytical_source(
            db,
            actor,
            storage,
            dataset_id=dataset_id,
            version_id=version_id,
            cleaning_run_id=cleaning_run_id,
            permission=ProjectPermission.CREATE_CUSTOMIZE_DASHBOARD,
        )

        # Strip non-analytical control fields from config hash so identical analyses match cleanly
        if save_result and source.dataset.status != DatasetStatus.ACTIVE:
            raise ConflictError(
                "Archived datasets cannot persist new analytical results.",
                details={"code": "DATASET_ARCHIVED"},
            )
        if save_result and source.version.lifecycle_status == VersionLifecycleStatus.ARCHIVED:
            raise ConflictError(
                "Archived dataset versions cannot persist new analytical results.",
                details={"code": "VERSION_NOT_ELIGIBLE"},
            )
        raw_cfg = request_model.model_dump(
            mode="json", exclude={"idempotency_key", "save_result", "analysis_name"}
        )
        config_hash = _canonical_analysis_hash(source, analysis_type, raw_cfg)

        analysis = None
        if save_result and idempotency_key is not None:
            existing_idem = AnalyticsRepository.get_analysis_by_idempotency(
                db,
                workspace_id=source.workspace_id,
                project_id=source.project_id,
                dataset_id=source.dataset.id,
                idempotency_key=idempotency_key,
            )
            if existing_idem is not None:
                if existing_idem.config_hash != config_hash:
                    raise ConflictError(
                        "Idempotency key already used with a different analysis "
                        "configuration or source.",
                        details={"code": "IDEMPOTENCY_KEY_CONFLICT"},
                    )
                if existing_idem.status in (AnalysisStatus.PENDING, AnalysisStatus.PROCESSING):
                    raise ConflictError("An analysis with this idempotency key is in progress.")
                if existing_idem.status == AnalysisStatus.COMPLETED:
                    loaded = AnalyticsService._load_persisted_result(existing_idem, storage)
                    return {
                        "analysis": existing_idem,
                        "persisted": True,
                        "source_kind": source.source_kind,
                        "source_version_id": source.version.id,
                        "source_cleaning_run_id": cleaning_run_id,
                        "source_checksum_sha256": source.source_checksum_sha256,
                        "result": loaded,
                    }
                # Previously FAILED with identical config & key -> retry in-place cleanly
                analysis = existing_idem

        if not save_result:
            with (
                materialized_storage_file(
                    storage, source.storage_key, settings.CSV_TEMP_DIR
                ) as parquet_path,
                duckdb_connection(settings.CSV_TEMP_DIR) as conn,
            ):
                descriptors, by_name = inspect_parquet_descriptors(
                    conn, parquet_path, source.schema_columns_raw
                )
                result = runner(conn, parquet_path, descriptors, by_name, source)
            return {
                "analysis": None,
                "persisted": False,
                "source_kind": source.source_kind,
                "source_version_id": source.version.id,
                "source_cleaning_run_id": cleaning_run_id,
                "source_checksum_sha256": source.source_checksum_sha256,
                "result": result,
            }

        active_dup = AnalyticsRepository.get_active_analysis_for_config(
            db, source_version_id=source.version.id, config_hash=config_hash
        )
        if active_dup is not None:
            raise ConflictError(
                "An identical analysis is already executing on this dataset source.",
                details={"code": "CONCURRENT_ANALYSIS_RUN", "analysis_id": str(active_dup.id)},
            )

        if analysis is None:
            analysis = DatasetAnalysis(
                id=uuid.uuid4(),
                workspace_id=source.workspace_id,
                project_id=source.project_id,
                dataset_id=source.dataset.id,
                source_version_id=source.version.id,
                source_cleaning_run_id=source.cleaning_run.id if source.cleaning_run else None,
                analysis_type=analysis_type,
                analysis_name=analysis_name[:200],
                analysis_config=raw_cfg,
                config_hash=config_hash,
                idempotency_key=idempotency_key,
                source_checksum_sha256=source.source_checksum_sha256,
                engine_name="duckdb",
                engine_version=duckdb.__version__,
                status=AnalysisStatus.PROCESSING,
                started_at=datetime.now(UTC),
                created_by=actor.user_id,
            )
            try:
                AnalyticsRepository.create_analysis(db, analysis)
                db.commit()
                db.refresh(analysis)
            except IntegrityError as exc:
                db.rollback()
                raise ConflictError(
                    "Concurrent or duplicate idempotent analysis detected.",
                    details={"code": "ANALYSIS_CONFLICT"},
                ) from exc
        else:
            analysis.analysis_name = analysis_name[:200]
            analysis.status = AnalysisStatus.PROCESSING
            analysis.error_code = None
            analysis.error_message = None
            analysis.started_at = datetime.now(UTC)
            analysis.completed_at = None
            db.add(analysis)
            db.commit()
            db.refresh(analysis)

        persisted_storage_key: str | None = None
        t0 = time.perf_counter()
        try:
            with (
                materialized_storage_file(
                    storage, source.storage_key, settings.CSV_TEMP_DIR
                ) as parquet_path,
                duckdb_connection(settings.CSV_TEMP_DIR) as conn,
            ):
                descriptors, by_name = inspect_parquet_descriptors(
                    conn, parquet_path, source.schema_columns_raw
                )
                result = runner(conn, parquet_path, descriptors, by_name, source)

            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            encoded_bytes = json.dumps(result, separators=(",", ":"), ensure_ascii=False).encode(
                "utf-8"
            )
            payload_size = len(encoded_bytes)

            if payload_size <= settings.ANALYTICS_INLINE_RESULT_MAX_BYTES:
                analysis.result_payload = result
                analysis.result_storage_key = None
                inlined = True
            else:
                target_key = build_tenant_storage_key(
                    str(source.workspace_id),
                    str(source.project_id),
                    "datasets",
                    str(source.dataset.id),
                    "analyses",
                    str(analysis.id),
                    "result.json",
                )
                storage.save_stream(
                    target_key,
                    io.BytesIO(encoded_bytes),
                    content_type="application/json",
                    overwrite=False,
                )
                persisted_storage_key = target_key
                analysis.result_payload = None
                analysis.result_storage_key = target_key
                inlined = False

            analysis.result_metadata = {
                "execution_mode": "synchronous",
                "duration_ms": elapsed_ms,
                "source_kind": source.source_kind,
                "raw_csv_checksum_sha256": source.raw_csv_checksum_sha256,
                "result_inlined": inlined,
                "payload_size_bytes": payload_size,
                "warnings_count": len(result.get("warnings", [])),
            }
            analysis.status = AnalysisStatus.COMPLETED
            analysis.completed_at = datetime.now(UTC)
            db.commit()
            db.refresh(analysis)
            return {
                "analysis": analysis,
                "persisted": True,
                "source_kind": source.source_kind,
                "source_version_id": source.version.id,
                "source_cleaning_run_id": cleaning_run_id,
                "source_checksum_sha256": source.source_checksum_sha256,
                "result": result,
            }
        except ValidationError as exc:
            if db.in_transaction():
                db.rollback()
            if persisted_storage_key is not None:
                try:
                    storage.delete(persisted_storage_key)
                except Exception:
                    logger.warning(
                        "Failed deleting partial analysis artifact for analysis %s",
                        analysis.id,
                    )
            try:
                analysis.status = AnalysisStatus.FAILED
                analysis.error_code = (
                    str(exc.details.get("code"))
                    if isinstance(exc.details, dict) and "code" in exc.details
                    else "VALIDATION_ERROR"
                )
                analysis.error_message = exc.message[:500]
                analysis.completed_at = datetime.now(UTC)
                db.add(analysis)
                db.commit()
            except Exception:
                db.rollback()
            raise
        except Exception as exc:
            logger.exception("Analytical execution failed for analysis %s", analysis.id)
            if db.in_transaction():
                db.rollback()
            if persisted_storage_key is not None:
                try:
                    storage.delete(persisted_storage_key)
                except Exception:
                    logger.warning(
                        "Failed deleting partial analysis artifact for analysis %s",
                        analysis.id,
                    )
            try:
                analysis.status = AnalysisStatus.FAILED
                analysis.error_code = getattr(exc, "code", None) or "ANALYSIS_EXECUTION_FAILED"
                analysis.error_message = str(exc)[:500]
                analysis.completed_at = datetime.now(UTC)
                db.add(analysis)
                db.commit()
            except Exception:
                db.rollback()
            raise

    @staticmethod
    def _load_persisted_result(
        analysis: DatasetAnalysis, storage: StorageBackend
    ) -> dict[str, Any]:
        if analysis.result_payload is not None:
            return analysis.result_payload
        if analysis.result_storage_key:
            if not storage.exists(analysis.result_storage_key):
                raise StorageObjectNotFoundError(
                    "Stored analytical result artifact is missing from storage.",
                    details={"code": "ANALYSIS_ARTIFACT_MISSING"},
                )
            raw = b"".join(storage.open_stream(analysis.result_storage_key))
            return json.loads(raw.decode("utf-8"))
        return {}

    @staticmethod
    def run_auto(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID,
        request: AutoAnalysisRequest,
    ) -> dict[str, Any]:
        def _runner(
            conn: duckdb.DuckDBPyConnection,
            parquet_path: Path,
            descriptors: list[ColumnDescriptor],
            by_name: dict[str, ColumnDescriptor],
            source: ResolvedAnalyticalSource,
        ) -> dict[str, Any]:
            profile = (
                ProfilingRepository.get_profile_by_version(
                    db,
                    workspace_id=source.workspace_id,
                    project_id=source.project_id,
                    dataset_id=source.dataset.id,
                    version_id=source.version.id,
                )
                if source.cleaning_run is None
                else None
            )
            return run_auto_analysis(
                conn, parquet_path, descriptors, by_name, source, profile, request, settings
            )

        return AnalyticsService._execute_analysis(
            db,
            actor,
            settings,
            storage,
            dataset_id,
            version_id,
            analysis_type=AnalysisType.AUTO_DISCOVERY,
            request_model=request,
            default_name="Automatic Dataset Discovery",
            runner=_runner,
        )

    @staticmethod
    def run_numeric(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID,
        request: NumericAnalysisRequest,
    ) -> dict[str, Any]:
        return AnalyticsService._execute_analysis(
            db,
            actor,
            settings,
            storage,
            dataset_id,
            version_id,
            analysis_type=AnalysisType.NUMERIC_SUMMARY,
            request_model=request,
            default_name="Numeric Summary",
            runner=lambda conn, pq, descs, by_name, _src: run_numeric_analysis(
                conn, pq, descs, by_name, request, settings
            ),
        )

    @staticmethod
    def run_categorical(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID,
        request: CategoricalAnalysisRequest,
    ) -> dict[str, Any]:
        return AnalyticsService._execute_analysis(
            db,
            actor,
            settings,
            storage,
            dataset_id,
            version_id,
            analysis_type=AnalysisType.CATEGORICAL_SUMMARY,
            request_model=request,
            default_name="Categorical Frequency Summary",
            runner=lambda conn, pq, descs, by_name, _src: run_categorical_analysis(
                conn, pq, descs, by_name, request, settings
            ),
        )

    @staticmethod
    def run_aggregate(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID,
        request: GroupedAggregationRequest,
    ) -> dict[str, Any]:
        return AnalyticsService._execute_analysis(
            db,
            actor,
            settings,
            storage,
            dataset_id,
            version_id,
            analysis_type=AnalysisType.GROUPED_AGGREGATION,
            request_model=request,
            default_name=f"Grouped Aggregation ({', '.join(request.group_by[:3])})",
            runner=lambda conn, pq, _descs, by_name, _src: run_grouped_aggregation(
                conn, pq, by_name, request, settings
            ),
        )

    @staticmethod
    def run_trend(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID,
        request: TrendAnalysisRequest,
    ) -> dict[str, Any]:
        return AnalyticsService._execute_analysis(
            db,
            actor,
            settings,
            storage,
            dataset_id,
            version_id,
            analysis_type=AnalysisType.TIME_TREND,
            request_model=request,
            default_name=f"{request.granularity.value.title()} Trend ({request.date_column})",
            runner=lambda conn, pq, _descs, by_name, _src: run_trend_analysis(
                conn, pq, by_name, request, settings
            ),
        )

    @staticmethod
    def run_correlation(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID,
        request: CorrelationAnalysisRequest,
    ) -> dict[str, Any]:
        return AnalyticsService._execute_analysis(
            db,
            actor,
            settings,
            storage,
            dataset_id,
            version_id,
            analysis_type=AnalysisType.CORRELATION,
            request_model=request,
            default_name=f"Correlation Analysis ({request.method})",
            runner=lambda conn, pq, descs, by_name, _src: run_correlation_analysis(
                conn, pq, descs, by_name, request, settings
            ),
        )

    @staticmethod
    def run_distribution(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID,
        request: DistributionAnalysisRequest,
    ) -> dict[str, Any]:
        return AnalyticsService._execute_analysis(
            db,
            actor,
            settings,
            storage,
            dataset_id,
            version_id,
            analysis_type=AnalysisType.DISTRIBUTION,
            request_model=request,
            default_name=f"Distribution ({request.column})",
            runner=lambda conn, pq, descs, by_name, _src: run_distribution_analysis(
                conn, pq, descs, by_name, request, settings
            ),
        )

    @staticmethod
    def run_outliers(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID,
        request: OutlierAnalysisRequest,
    ) -> dict[str, Any]:
        return AnalyticsService._execute_analysis(
            db,
            actor,
            settings,
            storage,
            dataset_id,
            version_id,
            analysis_type=AnalysisType.OUTLIER_ANALYSIS,
            request_model=request,
            default_name=f"Outlier Detection ({request.method})",
            runner=lambda conn, pq, descs, by_name, _src: run_outlier_analysis(
                conn, pq, descs, by_name, request, settings
            ),
        )

    @staticmethod
    def run_relationships(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID,
        request: RelationshipDiscoveryRequest,
    ) -> dict[str, Any]:
        return AnalyticsService._execute_analysis(
            db,
            actor,
            settings,
            storage,
            dataset_id,
            version_id,
            analysis_type=AnalysisType.RELATIONSHIP_DISCOVERY,
            request_model=request,
            default_name="Relationship Discovery",
            runner=lambda conn, pq, descs, by_name, _src: run_relationship_discovery(
                conn, pq, descs, by_name, request, settings
            ),
        )

    @staticmethod
    def get_overview(
        db: Session,
        actor: ActorIdentity,
        settings: Settings,
        storage: StorageBackend,
        dataset_id: uuid.UUID,
        version_id: uuid.UUID,
        *,
        cleaning_run_id: uuid.UUID | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        source = resolve_analytical_source(
            db,
            actor,
            storage,
            dataset_id=dataset_id,
            version_id=version_id,
            cleaning_run_id=cleaning_run_id,
            permission=ProjectPermission.INSPECT_DATA,
        )
        ctx = resolve_project_access(
            db,
            actor,
            source.project_id,
            expected_workspace_id=source.workspace_id,
            permission=ProjectPermission.INSPECT_DATA,
        )
        is_viewer = ctx.effective_project_role == ProjectRole.VIEWER

        with (
            materialized_storage_file(
                storage, source.storage_key, settings.CSV_TEMP_DIR
            ) as parquet_path,
            duckdb_connection(settings.CSV_TEMP_DIR) as conn,
        ):
            descriptors, _ = inspect_parquet_descriptors(
                conn, parquet_path, source.schema_columns_raw
            )
            total_rows, _classified, grouped, _warnings = classify_columns(
                conn, parquet_path, descriptors, None, settings
            )

        available_types: list[str] = []
        if total_rows > 0:
            if grouped["numeric_measures"]:
                available_types.extend(["numeric_summary", "distribution", "outlier_analysis"])
            if len(grouped["numeric_measures"]) >= 2:
                available_types.append("correlation")
            if grouped["categorical_dimensions"] or grouped["boolean_columns"]:
                available_types.extend(["categorical_summary", "grouped_aggregation"])
            if grouped["temporal_dimensions"]:
                available_types.append("time_trend")
            available_types.append("relationship_discovery")

        items, total = AnalyticsRepository.list_analyses(
            db,
            workspace_id=source.workspace_id,
            project_id=source.project_id,
            dataset_id=source.dataset.id,
            source_version_id=source.version.id,
            source_cleaning_run_id=cleaning_run_id,
            completed_only=is_viewer,
            limit=limit,
            offset=0,
        )

        return {
            "dataset_id": source.dataset.id,
            "source_version_id": source.version.id,
            "source_cleaning_run_id": source.cleaning_run.id if source.cleaning_run else None,
            "source_kind": source.source_kind,
            "source_checksum_sha256": source.source_checksum_sha256,
            "available_analysis_types": available_types,
            "column_classifications": grouped,
            "saved_analyses": items,
            "total_saved": total,
        }

    @staticmethod
    def list_history(
        db: Session,
        actor: ActorIdentity,
        dataset_id: uuid.UUID,
        *,
        source_version_id: uuid.UUID | None = None,
        source_cleaning_run_id: uuid.UUID | None = None,
        analysis_type: AnalysisType | None = None,
        status: AnalysisStatus | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[DatasetAnalysis], int]:
        from app.repositories.dataset_repository import DatasetRepository

        dataset = DatasetRepository.get_dataset_by_id(db, dataset_id)
        if dataset is None:
            raise NotFoundError("Dataset not found.")
        ctx = resolve_project_access(
            db,
            actor,
            dataset.project_id,
            expected_workspace_id=dataset.workspace_id,
            permission=ProjectPermission.INSPECT_DATA,
        )
        completed_only = ctx.effective_project_role == ProjectRole.VIEWER
        return AnalyticsRepository.list_analyses(
            db,
            workspace_id=dataset.workspace_id,
            project_id=dataset.project_id,
            dataset_id=dataset.id,
            source_version_id=source_version_id,
            source_cleaning_run_id=source_cleaning_run_id,
            analysis_type=analysis_type,
            status=status,
            completed_only=completed_only,
            limit=limit,
            offset=offset,
        )

    @staticmethod
    def get_analysis(
        db: Session,
        actor: ActorIdentity,
        dataset_id: uuid.UUID,
        analysis_id: uuid.UUID,
    ) -> DatasetAnalysis:
        from app.repositories.dataset_repository import DatasetRepository

        dataset = DatasetRepository.get_dataset_by_id(db, dataset_id)
        if dataset is None:
            raise NotFoundError("Dataset not found.")
        ctx = resolve_project_access(
            db,
            actor,
            dataset.project_id,
            expected_workspace_id=dataset.workspace_id,
            permission=ProjectPermission.INSPECT_DATA,
        )
        analysis = AnalyticsRepository.get_analysis_by_id(
            db,
            workspace_id=dataset.workspace_id,
            project_id=dataset.project_id,
            dataset_id=dataset.id,
            analysis_id=analysis_id,
        )
        if analysis is None:
            raise NotFoundError("Analysis record not found in this dataset.")
        if (
            ctx.effective_project_role == ProjectRole.VIEWER
            and analysis.status != AnalysisStatus.COMPLETED
        ):
            raise ForbiddenError("Viewers may inspect only completed analytical runs.")
        return analysis

    @staticmethod
    def get_analysis_result(
        db: Session,
        actor: ActorIdentity,
        storage: StorageBackend,
        dataset_id: uuid.UUID,
        analysis_id: uuid.UUID,
    ) -> tuple[DatasetAnalysis, dict[str, Any]]:
        analysis = AnalyticsService.get_analysis(db, actor, dataset_id, analysis_id)
        if analysis.status != AnalysisStatus.COMPLETED:
            raise ConflictError(
                "Analysis result is only available when status is COMPLETED.",
                details={"code": "ANALYSIS_NOT_COMPLETED", "status": analysis.status.value},
            )
        result = AnalyticsService._load_persisted_result(analysis, storage)
        return analysis, result
